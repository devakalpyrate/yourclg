import logging
import time
from typing import Optional
from urllib.parse import quote
from psycopg2.extras import RealDictCursor

from backend.core.crypto import (
    decrypt_payload,
    decrypt_phone,
    decrypt_text,
    encrypt_payload,
    encrypt_phone,
    encrypt_text,
    hash_email,
)
from backend.core.database import (
    _ensure_two_table_schema,
    _is_pg_configured,
    _is_rest_configured,
    _is_valid_uuid,
    _rest_request,
    get_db_conn,
    get_db_tables,
    is_db_configured,
)

logger = logging.getLogger("btechx.db")

_PREFS_CACHE: dict[str, tuple[float, dict]] = {}
_PREFS_CACHE_TTL_S = 60.0


def _decode_user_row(row: Optional[dict]) -> Optional[dict]:
    if not row:
        return None
    out = dict(row)
    for field in ("name", "email", "phone", "college_name", "course", "branch"):
        if field in out:
            out[field] = decrypt_text(str(out.get(field) or ""))
    return out


def upsert_user_on_login(
    email: str,
    name: str,
    google_login: bool,
    year: Optional[int] = None,
) -> Optional[dict]:
    """Create or update user in public.users. Leaves year/course/branch blank on new login."""
    if not is_db_configured() or not email:
        return None
    clean_email = email.strip().lower()
    email_h = hash_email(clean_email)
    clean_name = (name or clean_email.split("@")[0]).strip()[:80]
    enc_email = encrypt_text(clean_email, max_len=320)
    enc_name = encrypt_text(clean_name, max_len=80)
    clean_year = max(1, min(4, int(year))) if year in (1, 2, 3, 4, "1", "2", "3", "4") else None
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        SELECT id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted, encrypted_prefs, email_hash
                        FROM public.users
                        WHERE email_hash = %s OR LOWER(email) = LOWER(%s)
                        LIMIT 1;
                        """,
                        (email_h, clean_email),
                    )
                    existing_row = cur.fetchone()
                    if existing_row:
                        decoded_name = decrypt_text(str(existing_row.get("name") or ""))
                        final_name_enc = existing_row.get("name") if (decoded_name and str(existing_row.get("name") or "").startswith("aes256gcm.")) else encrypt_text(decoded_name or clean_name, max_len=80)
                        final_email_enc = existing_row.get("email") if str(existing_row.get("email") or "").startswith("aes256gcm.") else enc_email
                        cur.execute(
                            """
                            UPDATE public.users
                            SET name = %s,
                                email = %s,
                                email_hash = %s,
                                last_login_at = NOW(),
                                updated_at = NOW()
                            WHERE id = %s::uuid
                            RETURNING id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted, encrypted_prefs;
                            """,
                            (final_name_enc, final_email_enc, email_h, existing_row["id"]),
                        )
                    else:
                        # Fresh start: remove any prior archived row from deleted_users so re-login is treated strictly as new
                        cur.execute(
                            "DELETE FROM public.deleted_users WHERE email_hash = %s OR LOWER(email) = LOWER(%s);",
                            (email_h, clean_email),
                        )
                        cur.execute(
                            """
                            INSERT INTO public.users (name, email, email_hash, google_login, year)
                            VALUES (%s, %s, %s, %s, %s)
                            RETURNING id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted, encrypted_prefs;
                            """,
                            (enc_name, enc_email, email_h, bool(google_login), clean_year),
                        )
                        row = cur.fetchone()
                        if row and row.get("id"):
                            cur.execute(
                                """
                                INSERT INTO public.user_xchat_state (user_id, xchat_msg_count, xchat_window_start, yt_search_count, yt_window_start, updated_at)
                                SELECT %s::uuid, xchat_msg_count, xchat_window_start, yt_search_count, yt_window_start, NOW()
                                FROM public.email_quota_guard
                                WHERE email_hash = %s
                                ON CONFLICT (user_id) DO NOTHING;
                                """,
                                (str(row["id"]), email_h),
                            )
                        return _decode_user_row(row)
                    row = cur.fetchone()
                    return _decode_user_row(row)
    except Exception as exc:
        logger.warning("upsert_user_on_login pg failed: %s", exc)
    if _is_rest_configured():
        try:
            q_email = quote(clean_email, safe="")
            q_hash = quote(email_h, safe="")
            existing = _rest_request(
                "GET",
                f"users?select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted,encrypted_prefs,email_hash&or=(email_hash.eq.{q_hash},email.ilike.{q_email})&limit=1",
            )
            if isinstance(existing, list) and existing:
                row = existing[0]
                patch = {}
                decoded_name = decrypt_text(str(row.get("name") or ""))
                if not decoded_name and clean_name:
                    patch["name"] = enc_name
                    row["name"] = enc_name
                elif decoded_name and not str(row.get("name") or "").startswith("aes256gcm."):
                    patch["name"] = encrypt_text(decoded_name, max_len=80)
                    row["name"] = patch["name"]
                if not str(row.get("email") or "").startswith("aes256gcm."):
                    patch["email"] = enc_email
                    row["email"] = enc_email
                if row.get("email_hash") != email_h:
                    patch["email_hash"] = email_h
                if patch:
                    _rest_request("PATCH", f"users?id=eq.{quote(str(row['id']), safe='')}", patch)
                return _decode_user_row(row)
            # Fresh start: remove any prior archived row from deleted_users so re-login is treated strictly as new
            try:
                _rest_request(
                    "DELETE",
                    f"deleted_users?or=(email_hash.eq.{q_hash},email.ilike.{q_email})",
                )
            except Exception:
                pass
            created = _rest_request(
                "POST",
                "users?select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted,encrypted_prefs",
                {
                    "name": enc_name,
                    "email": enc_email,
                    "email_hash": email_h,
                    "google_login": bool(google_login),
                    "year": clean_year,
                },
                prefer="return=representation",
            )
            if isinstance(created, list) and created:
                new_row = created[0]
                new_uid = str(new_row.get("id") or "")
                if new_uid and _is_valid_uuid(new_uid):
                    try:
                        qrows = _rest_request("GET", f"email_quota_guard?select=xchat_msg_count,xchat_window_start,yt_search_count,yt_window_start&email_hash=eq.{q_hash}&limit=1")
                        if isinstance(qrows, list) and qrows:
                            qr = qrows[0]
                            _rest_request(
                                "POST",
                                "user_xchat_state?on_conflict=user_id",
                                {
                                    "user_id": new_uid,
                                    "xchat_msg_count": int(qr.get("xchat_msg_count") or 0),
                                    "xchat_window_start": float(qr.get("xchat_window_start") or 0),
                                    "yt_search_count": int(qr.get("yt_search_count") or 0),
                                    "yt_window_start": float(qr.get("yt_window_start") or 0),
                                },
                                prefer="resolution=merge-duplicates",
                            )
                    except Exception:
                        pass
                return _decode_user_row(new_row)
        except Exception as exc:
            logger.warning("upsert_user_on_login rest failed: %s", exc)
    return None


def get_profile_auth_info(email: str = "", user_id: str = "") -> Optional[dict]:
    if not is_db_configured() or (not email and not user_id):
        return None
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    if user_id and _is_valid_uuid(user_id):
                        cur.execute(
                            """
                            SELECT id::text, name, email, phone, college_name, course, branch, google_login, year, is_public, terms_accepted, terms_accepted_at
                            FROM public.users
                            WHERE id = %s::uuid
                            LIMIT 1;
                            """,
                            (user_id,),
                        )
                        row = cur.fetchone()
                        if row:
                            return _decode_user_row(row)
                    if email:
                        email_h = hash_email(email)
                        cur.execute(
                            """
                            SELECT id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted, terms_accepted_at
                            FROM public.users
                            WHERE email_hash = %s OR LOWER(email) = LOWER(%s)
                            LIMIT 1;
                            """,
                            (email_h, email.strip()),
                        )
                        row = cur.fetchone()
                        if row:
                            return _decode_user_row(row)
    except Exception as exc:
        logger.warning("get_profile_auth_info pg failed: %s", exc)
    if _is_rest_configured():
        try:
            if user_id and _is_valid_uuid(user_id):
                rows = _rest_request(
                    "GET",
                    f"users?select=id,name,email,phone,college_name,course,branch,google_login,year,is_public,terms_accepted,terms_accepted_at&id=eq.{quote(str(user_id), safe='')}&limit=1",
                )
                if isinstance(rows, list) and rows:
                    return _decode_user_row(rows[0])
            if email:
                email_h = hash_email(email)
                rows = _rest_request(
                    "GET",
                    f"users?select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted,terms_accepted_at&or=(email_hash.eq.{quote(email_h, safe='')},email.ilike.{quote(email.strip(), safe='')})&limit=1",
                )
                if isinstance(rows, list) and rows:
                    return _decode_user_row(rows[0])
        except Exception as exc:
            logger.warning("get_profile_auth_info rest failed: %s", exc)
    return None


def check_user_exists(email: str = "", user_id: str = "") -> Optional[bool]:
    """Return True if user exists in DB, False if confirmed missing, or None on DB error."""
    if not is_db_configured() or (not email and not user_id):
        return None
    clean_email = (email or "").strip().lower()
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    if user_id and _is_valid_uuid(user_id):
                        cur.execute("SELECT 1 FROM public.users WHERE id = %s::uuid LIMIT 1;", (user_id,))
                        if cur.fetchone():
                            return True
                    if clean_email:
                        email_h = hash_email(clean_email)
                        cur.execute("SELECT 1 FROM public.users WHERE email_hash = %s OR LOWER(email) = LOWER(%s) LIMIT 1;", (email_h, clean_email))
                        if cur.fetchone():
                            return True
                    return False
    except Exception as exc:
        logger.warning("check_user_exists pg failed: %s", exc)
    if _is_rest_configured():
        try:
            if user_id and _is_valid_uuid(user_id):
                rows = _rest_request("GET", f"users?select=id&id=eq.{quote(str(user_id), safe='')}&limit=1")
                if isinstance(rows, list):
                    return len(rows) > 0
            if clean_email:
                email_h = hash_email(clean_email)
                rows = _rest_request("GET", f"users?select=id&or=(email_hash.eq.{quote(email_h, safe='')},email.ilike.{quote(clean_email, safe='')})&limit=1")
                if isinstance(rows, list):
                    return len(rows) > 0
        except Exception as exc:
            logger.warning("check_user_exists rest failed: %s", exc)
    return None


def get_user_account_epoch(email: str = "", user_id: str = "") -> dict:
    """Return active account created_at_ms and latest deleted_at_ms for stale-backup detection."""
    out = {"user_id": str(user_id or ""), "created_at_ms": 0, "latest_deleted_at_ms": 0}
    if not is_db_configured() or (not email and not user_id):
        return out
    clean_email = (email or "").strip().lower()
    try:
        with get_db_conn() as conn:
            if conn is None:
                return out
            with conn.cursor() as cur:
                if user_id and _is_valid_uuid(user_id):
                    cur.execute(
                        "SELECT id::text, FLOOR(EXTRACT(EPOCH FROM created_at) * 1000)::bigint FROM public.users WHERE id = %s::uuid LIMIT 1;",
                        (user_id,),
                    )
                    r = cur.fetchone()
                    if r:
                        out["user_id"] = str(r[0])
                        out["created_at_ms"] = int(r[1] or 0)
                elif clean_email:
                    email_h = hash_email(clean_email)
                    cur.execute(
                        "SELECT id::text, FLOOR(EXTRACT(EPOCH FROM created_at) * 1000)::bigint FROM public.users WHERE email_hash = %s OR LOWER(email) = LOWER(%s) LIMIT 1;",
                        (email_h, clean_email),
                    )
                    r = cur.fetchone()
                    if r:
                        out["user_id"] = str(r[0])
                        out["created_at_ms"] = int(r[1] or 0)
                if clean_email:
                    email_h = hash_email(clean_email)
                    cur.execute(
                        "SELECT COALESCE(FLOOR(EXTRACT(EPOCH FROM MAX(deleted_at)) * 1000)::bigint, 0) FROM public.deleted_users WHERE email_hash = %s OR LOWER(email) = LOWER(%s);",
                        (email_h, clean_email),
                    )
                    dr = cur.fetchone()
                    if dr:
                        out["latest_deleted_at_ms"] = int(dr[0] or 0)
    except Exception as exc:
        logger.warning("get_user_account_epoch pg failed: %s", exc)
    return out


def mark_terms_accepted(
    user_id: str = "",
    email: str = "",
    name: str = "",
    year: int = 1,
    google_login: bool = False,
) -> bool:
    """Persist Terms & Conditions acceptance in public.users."""
    if not is_db_configured() or (not user_id and not email):
        return False
    clean_email = email.strip().lower()
    email_h = hash_email(clean_email)
    clean_name = (name or clean_email.split("@")[0] or "Student").strip()[:80]
    enc_email = encrypt_text(clean_email, max_len=320)
    enc_name = encrypt_text(clean_name, max_len=80)
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor() as cur:
                _ensure_two_table_schema(cur)
                if clean_email:
                    cur.execute(
                        "SELECT id::text FROM public.users WHERE email_hash = %s OR LOWER(email) = LOWER(%s) LIMIT 1;",
                        (email_h, clean_email),
                    )
                    found = cur.fetchone()
                    if found:
                        cur.execute(
                            """
                            UPDATE public.users
                            SET terms_accepted = TRUE,
                                terms_accepted_at = COALESCE(terms_accepted_at, NOW()),
                                email_hash = %s,
                                updated_at = NOW()
                            WHERE id = %s::uuid;
                            """,
                            (email_h, found[0]),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO public.users (name, email, email_hash, google_login, year, terms_accepted, terms_accepted_at)
                            VALUES (%s, %s, %s, %s, %s, TRUE, NOW());
                            """,
                            (enc_name, enc_email, email_h, bool(google_login), max(1, min(4, int(year or 1)))),
                        )
                else:
                    cur.execute(
                        """
                        UPDATE public.users
                        SET terms_accepted = TRUE,
                            terms_accepted_at = COALESCE(terms_accepted_at, NOW()),
                            updated_at = NOW()
                        WHERE id = %s::uuid;
                        """,
                        (user_id,),
                    )
        return True
    except Exception as exc:
        logger.warning("mark_terms_accepted pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone

            now_iso = datetime.now(timezone.utc).isoformat()
            if clean_email:
                existing = _rest_request(
                    "GET",
                    f"users?select=id,terms_accepted_at&or=(email_hash.eq.{quote(email_h, safe='')},email.ilike.{quote(clean_email, safe='')})&limit=1",
                )
                if isinstance(existing, list) and existing:
                    row = existing[0]
                    _rest_request(
                        "PATCH",
                        f"users?id=eq.{quote(str(row['id']), safe='')}",
                        {
                            "terms_accepted": True,
                            "terms_accepted_at": row.get("terms_accepted_at") or now_iso,
                            "email_hash": email_h,
                            "updated_at": now_iso,
                        },
                    )
                else:
                    _rest_request(
                        "POST",
                        "users",
                        {
                            "name": enc_name,
                            "email": enc_email,
                            "email_hash": email_h,
                            "google_login": bool(google_login),
                            "year": max(1, min(4, int(year or 1))),
                            "terms_accepted": True,
                            "terms_accepted_at": now_iso,
                        },
                    )
                return True
            if user_id:
                _rest_request(
                    "PATCH",
                    f"users?id=eq.{quote(str(user_id), safe='')}",
                    {
                        "terms_accepted": True,
                        "terms_accepted_at": now_iso,
                        "updated_at": now_iso,
                    },
                )
                return True
        except Exception as exc:
            logger.warning("mark_terms_accepted rest failed: %s", exc)
    return False


def update_user_profile(
    user_id: str,
    email: str,
    name: str,
    year: Optional[int] = None,
    phone: str = "",
    college_name: str = "",
    course: str = "",
    branch: str = "",
) -> Optional[dict]:
    """Update editable user profile fields (name, year, phone, college_name, course, branch). Email stays locked."""
    if not is_db_configured() or (not user_id and not email):
        return None
    clean_email = (email or "").strip().lower()
    email_h = hash_email(clean_email) if clean_email else ""
    clean_name = (name or "").strip()[:80]
    enc_name = encrypt_text(clean_name, max_len=80) if clean_name else ""
    clean_year = max(1, min(4, int(year))) if year in (1, 2, 3, 4, "1", "2", "3", "4") else None
    clean_phone = (phone or "").strip()[:20]
    enc_phone = encrypt_phone(clean_phone)
    enc_college = encrypt_text(college_name, max_len=120)
    enc_course = encrypt_text(course, max_len=80)
    enc_branch = encrypt_text(branch, max_len=80)
    try:
        with get_db_conn() as conn:
            if conn is None:
                return None
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_two_table_schema(cur)
                if clean_email:
                    cur.execute(
                        """
                        UPDATE public.users
                        SET name = COALESCE(NULLIF(%s, ''), name),
                            year = %s,
                            phone = %s,
                            college_name = %s,
                            course = %s,
                            branch = %s,
                            email_hash = COALESCE(NULLIF(email_hash, ''), %s),
                            updated_at = NOW()
                        WHERE email_hash = %s OR LOWER(email) = LOWER(%s)
                        RETURNING id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted;
                        """,
                        (enc_name, clean_year, enc_phone, enc_college, enc_course, enc_branch, email_h, email_h, clean_email),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE public.users
                        SET name = COALESCE(NULLIF(%s, ''), name),
                            year = %s,
                            phone = %s,
                            college_name = %s,
                            course = %s,
                            branch = %s,
                            updated_at = NOW()
                        WHERE id = %s::uuid
                        RETURNING id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted;
                        """,
                        (enc_name, clean_year, enc_phone, enc_college, enc_course, enc_branch, user_id),
                    )
                row = cur.fetchone()
                if row:
                    _PREFS_CACHE.pop(str(row["id"]), None)
                    return _decode_user_row(row)
    except Exception as exc:
        logger.warning("update_user_profile pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone

            patch_data = {
                "year": clean_year,
                "phone": enc_phone,
                "college_name": enc_college,
                "course": enc_course,
                "branch": enc_branch,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            if enc_name:
                patch_data["name"] = enc_name
            if email_h:
                patch_data["email_hash"] = email_h
            filter_q = f"or=(email_hash.eq.{quote(email_h, safe='')},email.ilike.{quote(clean_email, safe='')})" if clean_email else f"id=eq.{quote(str(user_id), safe='')}"
            rows = _rest_request(
                "PATCH",
                f"users?{filter_q}&select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted",
                patch_data,
                prefer="return=representation",
            )
            if isinstance(rows, list) and rows:
                _PREFS_CACHE.pop(str(rows[0]["id"]), None)
                return _decode_user_row(rows[0])
        except Exception as exc:
            logger.warning("update_user_profile rest failed: %s", exc)
    return None


def save_user_preferences(user_id: str, prefs: dict) -> bool:
    """Persist encrypted user settings and parameterized is_public flag in public.users."""
    if not is_db_configured() or not user_id or not _is_valid_uuid(user_id):
        return False
    clean_prefs = {
        "light_theme": bool(prefs.get("light_theme", False)),
        "minimal_mode": bool(prefs.get("minimal_mode", False)),
        "selected_year": max(1, min(4, int(prefs.get("selected_year") or 1))),
        "public_profile": bool(prefs.get("public_profile", False)),
    }
    encrypted = encrypt_payload(clean_prefs)
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        UPDATE public.users
                        SET year = %s,
                            is_public = %s,
                            encrypted_prefs = %s,
                            updated_at = NOW()
                        WHERE id = %s::uuid;
                        """,
                        (clean_prefs["selected_year"], clean_prefs["public_profile"], encrypted, user_id),
                    )
                if len(_PREFS_CACHE) > 500:
                    _PREFS_CACHE.clear()
                _PREFS_CACHE[user_id] = (time.time() + _PREFS_CACHE_TTL_S, clean_prefs)
                return True
    except Exception as exc:
        logger.warning("save_user_preferences pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone

            _rest_request(
                "PATCH",
                f"users?id=eq.{quote(str(user_id), safe='')}",
                {
                    "year": clean_prefs["selected_year"],
                    "is_public": clean_prefs["public_profile"],
                    "encrypted_prefs": encrypted,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            if len(_PREFS_CACHE) > 500:
                _PREFS_CACHE.clear()
            _PREFS_CACHE[user_id] = (time.time() + _PREFS_CACHE_TTL_S, clean_prefs)
            return True
        except Exception as exc:
            logger.warning("save_user_preferences rest failed: %s", exc)
    return False


def get_user_preferences(user_id: str) -> dict:
    """Fetch and decrypt user settings from public.users (cached 60s)."""
    default_prefs = {"light_theme": False, "minimal_mode": False, "selected_year": 1, "public_profile": False}
    if not is_db_configured() or not user_id or not _is_valid_uuid(user_id):
        return default_prefs
    now = time.time()
    cached = _PREFS_CACHE.get(user_id)
    if cached and now < cached[0]:
        return dict(cached[1])
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        SELECT year, is_public, encrypted_prefs
                        FROM public.users
                        WHERE id = %s::uuid
                        LIMIT 1;
                        """,
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if not row:
                        return default_prefs
                    dec = decrypt_payload(row.get("encrypted_prefs") or "")
                    result = {
                        "light_theme": bool(dec.get("light_theme", False)) if dec else False,
                        "minimal_mode": bool(dec.get("minimal_mode", False)) if dec else False,
                        "selected_year": int((dec.get("selected_year") if dec else None) or row.get("year") or 1),
                        "public_profile": bool(row.get("is_public", False)),
                    }
                    if len(_PREFS_CACHE) > 500:
                        _PREFS_CACHE.clear()
                    _PREFS_CACHE[user_id] = (now + _PREFS_CACHE_TTL_S, result)
                    return dict(result)
    except Exception as exc:
        logger.warning("get_user_preferences pg failed: %s", exc)
    if _is_rest_configured():
        try:
            rows = _rest_request(
                "GET",
                f"users?select=year,is_public,encrypted_prefs&id=eq.{quote(str(user_id), safe='')}&limit=1",
            )
            if isinstance(rows, list) and rows:
                row = rows[0]
                dec = decrypt_payload(row.get("encrypted_prefs") or "")
                result = {
                    "light_theme": bool(dec.get("light_theme", False)) if dec else False,
                    "minimal_mode": bool(dec.get("minimal_mode", False)) if dec else False,
                    "selected_year": int((dec.get("selected_year") if dec else None) or row.get("year") or 1),
                    "public_profile": bool(row.get("is_public", False)),
                }
                if len(_PREFS_CACHE) > 500:
                    _PREFS_CACHE.clear()
                _PREFS_CACHE[user_id] = (now + _PREFS_CACHE_TTL_S, result)
                return dict(result)
        except Exception as exc:
            logger.warning("get_user_preferences rest failed: %s", exc)
    return default_prefs


def archive_deleted_user(
    user_id: str,
    email: str,
    name: str = "",
    year: int = 1,
    google_login: bool = False,
    reason: str = "",
    snapshot: Optional[dict] = None,
) -> bool:
    """Encrypt & archive user into public.deleted_users for 7 days, then delete from public.users."""
    if not is_db_configured():
        return False
    from datetime import datetime, timedelta, timezone

    clean_email = (email or "").strip().lower()
    email_h = hash_email(clean_email)
    full_snapshot = dict(snapshot or {})

    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        "SELECT * FROM public.users WHERE email_hash = %s OR LOWER(email) = LOWER(%s) LIMIT 1;",
                        (email_h, clean_email),
                    )
                    row = cur.fetchone()
                    if row:
                        user_id = str(row["id"])
                        decoded_row = _decode_user_row(row) or {}
                        name = name or decoded_row.get("name", "")
                        year = int(row.get("year") or year or 1)
                        google_login = bool(row.get("google_login", google_login))
                        full_snapshot["user_row"] = {
                            k: str(v) if not isinstance(v, (int, float, bool, type(None))) else v
                            for k, v in dict(decoded_row).items()
                        }
                    full_snapshot.update({"archived_name": name, "archived_email": clean_email, "archived_reason": reason})

                    encrypted_snap = encrypt_payload(full_snapshot)
                    encrypted_name = encrypt_text(name or "Deleted User")
                    encrypted_email = encrypt_text(clean_email)
                    encrypted_reason = encrypt_text(reason or "") if reason else ""
                    cur.execute("DELETE FROM public.deleted_users WHERE purge_at <= NOW();")
                    if user_id and _is_valid_uuid(user_id):
                        cur.execute(
                            """
                            INSERT INTO public.email_quota_guard (email_hash, xchat_msg_count, xchat_window_start, yt_search_count, yt_window_start, updated_at)
                            SELECT %s, xchat_msg_count, xchat_window_start, yt_search_count, yt_window_start, NOW()
                            FROM public.user_xchat_state
                            WHERE user_id = %s::uuid
                            ON CONFLICT (email_hash) DO UPDATE
                              SET xchat_msg_count = GREATEST(public.email_quota_guard.xchat_msg_count, EXCLUDED.xchat_msg_count),
                                  xchat_window_start = GREATEST(public.email_quota_guard.xchat_window_start, EXCLUDED.xchat_window_start),
                                  yt_search_count = GREATEST(public.email_quota_guard.yt_search_count, EXCLUDED.yt_search_count),
                                  yt_window_start = GREATEST(public.email_quota_guard.yt_window_start, EXCLUDED.yt_window_start),
                                  updated_at = NOW();
                            """,
                            (email_h, str(user_id)),
                        )
                        cur.execute(
                            "DELETE FROM public.user_xchat_state WHERE user_id = %s::uuid;",
                            (str(user_id),),
                        )
                    cur.execute(
                        """
                        INSERT INTO public.deleted_users
                            (original_user_id, name, email, email_hash, google_login, year, reason, encrypted_snapshot, deleted_at, purge_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW() + INTERVAL '7 days');
                        """,
                        (
                            str(user_id or ""),
                            encrypted_name,
                            encrypted_email,
                            email_h,
                            bool(google_login),
                            int(year or 1),
                            encrypted_reason,
                            encrypted_snap,
                        ),
                    )
                    cur.execute(
                        "DELETE FROM public.users WHERE email_hash = %s OR LOWER(email) = LOWER(%s);",
                        (email_h, clean_email),
                    )
                _PREFS_CACHE.pop(str(user_id), None)
                return True
    except Exception as exc:
        logger.warning("archive_deleted_user pg failed: %s", exc)

    if _is_rest_configured():
        try:
            now_dt = datetime.now(timezone.utc)
            now_iso = now_dt.isoformat()
            purge_iso = (now_dt + timedelta(days=7)).isoformat()
            _rest_request("DELETE", f"deleted_users?purge_at=lte.{quote(now_iso, safe='')}")

            rows = _rest_request(
                "GET",
                f"users?select=*&or=(email_hash.eq.{quote(email_h, safe='')},email.ilike.{quote(clean_email, safe='')})&limit=1",
            )
            if isinstance(rows, list) and rows:
                row = rows[0]
                user_id = str(row.get("id") or user_id)
                decoded_row = _decode_user_row(row) or {}
                name = name or decoded_row.get("name", "")
                year = int(row.get("year") or year or 1)
                google_login = bool(row.get("google_login", google_login))
                full_snapshot["user_row"] = {
                    k: str(v) if not isinstance(v, (int, float, bool, type(None))) else v
                    for k, v in dict(decoded_row).items()
                }
            full_snapshot.update({"archived_name": name, "archived_email": clean_email, "archived_reason": reason})

            if user_id and _is_valid_uuid(user_id):
                try:
                    srows = _rest_request("GET", f"user_xchat_state?select=xchat_msg_count,xchat_window_start,yt_search_count,yt_window_start&user_id=eq.{quote(str(user_id), safe='')}&limit=1")
                    if isinstance(srows, list) and srows:
                        sr = srows[0]
                        _rest_request(
                            "POST",
                            "email_quota_guard?on_conflict=email_hash",
                            {
                                "email_hash": email_h,
                                "xchat_msg_count": int(sr.get("xchat_msg_count") or 0),
                                "xchat_window_start": float(sr.get("xchat_window_start") or 0),
                                "yt_search_count": int(sr.get("yt_search_count") or 0),
                                "yt_window_start": float(sr.get("yt_window_start") or 0),
                                "updated_at": now_iso,
                            },
                            prefer="resolution=merge-duplicates",
                        )
                except Exception:
                    pass
                _rest_request("DELETE", f"user_xchat_state?user_id=eq.{quote(str(user_id), safe='')}")

            _rest_request(
                "POST",
                "deleted_users",
                {
                    "original_user_id": str(user_id or ""),
                    "name": encrypt_text(name or "Deleted User"),
                    "email": encrypt_text(clean_email),
                    "email_hash": email_h,
                    "google_login": bool(google_login),
                    "year": int(year or 1),
                    "reason": encrypt_text(reason or "") if reason else "",
                    "encrypted_snapshot": encrypt_payload(full_snapshot),
                    "deleted_at": now_iso,
                    "purge_at": purge_iso,
                },
            )
            _rest_request(
                "DELETE",
                f"users?or=(email_hash.eq.{quote(email_h, safe='')},email.ilike.{quote(clean_email, safe='')})",
            )
            _PREFS_CACHE.pop(str(user_id), None)
            return True
        except Exception as exc:
            logger.warning("archive_deleted_user rest failed: %s", exc)
    return False


def purge_expired_deleted_users() -> int:
    """Purge all rows from public.deleted_users whose 7-day retention window has expired."""
    if not is_db_configured():
        return 0
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute("DELETE FROM public.deleted_users WHERE purge_at <= NOW();")
                    return int(cur.rowcount or 0)
    except Exception as exc:
        logger.warning("purge_expired_deleted_users pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone

            now_iso = datetime.now(timezone.utc).isoformat()
            rows = _rest_request(
                "DELETE",
                f"deleted_users?purge_at=lte.{quote(now_iso, safe='')}",
                prefer="return=representation",
            )
            return len(rows) if isinstance(rows, list) else 0
        except Exception as exc:
            logger.warning("purge_expired_deleted_users rest failed: %s", exc)
    return 0


def get_user_xchat_quota(user_id: str) -> Optional[tuple[float, int]]:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return None
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        "SELECT xchat_window_start, xchat_msg_count FROM public.user_xchat_state WHERE user_id = %s::uuid LIMIT 1;",
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        return float(row.get("xchat_window_start") or 0), int(row.get("xchat_msg_count") or 0)
                    return None
    except Exception as exc:
        logger.warning("get_user_xchat_quota pg failed: %s", exc)
    if _is_rest_configured():
        try:
            rows = _rest_request("GET", f"user_xchat_state?select=xchat_window_start,xchat_msg_count&user_id=eq.{quote(str(user_id), safe='')}&limit=1")
            if isinstance(rows, list) and rows:
                return float(rows[0].get("xchat_window_start") or 0), int(rows[0].get("xchat_msg_count") or 0)
        except Exception as exc:
            logger.warning("get_user_xchat_quota rest failed: %s", exc)
    return None


def save_user_xchat_quota(user_id: str, window_start: float, count: int) -> bool:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return False
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        INSERT INTO public.user_xchat_state (user_id, xchat_window_start, xchat_msg_count, updated_at)
                        VALUES (%s::uuid, %s, %s, NOW())
                        ON CONFLICT (user_id) DO UPDATE
                          SET xchat_window_start = EXCLUDED.xchat_window_start,
                              xchat_msg_count = EXCLUDED.xchat_msg_count,
                              updated_at = NOW();
                        """,
                        (user_id, float(window_start), int(count)),
                    )
                return True
    except Exception as exc:
        logger.warning("save_user_xchat_quota pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone
            _rest_request(
                "POST",
                "user_xchat_state?on_conflict=user_id",
                {
                    "user_id": user_id,
                    "xchat_window_start": float(window_start),
                    "xchat_msg_count": int(count),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                prefer="resolution=merge-duplicates",
            )
            return True
        except Exception as exc:
            logger.warning("save_user_xchat_quota rest failed: %s", exc)
    return False


def get_user_drive_status_snapshot(user_id: str) -> tuple[Optional[dict], int]:
    """Fetch encrypted_drive_token and xchat_chat_count in a single DB query."""
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return None, 0
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        "SELECT encrypted_drive_token, xchat_chat_count FROM public.user_xchat_state WHERE user_id = %s::uuid LIMIT 1;",
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if not row:
                        return None, 0
                    tok = decrypt_payload(row["encrypted_drive_token"]) if row.get("encrypted_drive_token") else None
                    cnt = max(0, int(row.get("xchat_chat_count") or 0))
                    return tok, cnt
    except Exception as exc:
        logger.warning("get_user_drive_status_snapshot pg failed: %s", exc)
    if _is_rest_configured():
        try:
            rows = _rest_request("GET", f"user_xchat_state?select=encrypted_drive_token,xchat_chat_count&user_id=eq.{quote(str(user_id), safe='')}&limit=1")
            if isinstance(rows, list) and rows:
                row = rows[0]
                tok = decrypt_payload(row["encrypted_drive_token"]) if row.get("encrypted_drive_token") else None
                cnt = max(0, int(row.get("xchat_chat_count") or 0))
                return tok, cnt
        except Exception as exc:
            logger.warning("get_user_drive_status_snapshot rest failed: %s", exc)
    return None, 0


def get_user_drive_tokens(user_id: str) -> Optional[dict]:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return None
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        "SELECT encrypted_drive_token FROM public.user_xchat_state WHERE user_id = %s::uuid LIMIT 1;",
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if row and row.get("encrypted_drive_token"):
                        return decrypt_payload(row["encrypted_drive_token"])
                    return None
    except Exception as exc:
        logger.warning("get_user_drive_tokens pg failed: %s", exc)
    if _is_rest_configured():
        try:
            rows = _rest_request("GET", f"user_xchat_state?select=encrypted_drive_token&user_id=eq.{quote(str(user_id), safe='')}&limit=1")
            if isinstance(rows, list) and rows and rows[0].get("encrypted_drive_token"):
                return decrypt_payload(rows[0]["encrypted_drive_token"])
        except Exception as exc:
            logger.warning("get_user_drive_tokens rest failed: %s", exc)
    return None


def save_user_drive_tokens(user_id: str, token_dict: Optional[dict]) -> bool:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return False
    enc = encrypt_payload(token_dict) if token_dict else ""
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        INSERT INTO public.user_xchat_state (user_id, encrypted_drive_token, updated_at)
                        VALUES (%s::uuid, %s, NOW())
                        ON CONFLICT (user_id) DO UPDATE
                          SET encrypted_drive_token = EXCLUDED.encrypted_drive_token,
                              updated_at = NOW();
                        """,
                        (user_id, enc),
                    )
                return True
    except Exception as exc:
        logger.warning("save_user_drive_tokens pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone
            _rest_request(
                "POST",
                "user_xchat_state?on_conflict=user_id",
                {
                    "user_id": user_id,
                    "encrypted_drive_token": enc,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                prefer="resolution=merge-duplicates",
            )
            return True
        except Exception as exc:
            logger.warning("save_user_drive_tokens rest failed: %s", exc)
    return False


def get_user_xchat_chat_count(user_id: str) -> int:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return 0
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        "SELECT xchat_chat_count FROM public.user_xchat_state WHERE user_id = %s::uuid LIMIT 1;",
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        return max(0, int(row.get("xchat_chat_count") or 0))
                    return 0
    except Exception as exc:
        logger.warning("get_user_xchat_chat_count pg failed: %s", exc)
    if _is_rest_configured():
        try:
            rows = _rest_request("GET", f"user_xchat_state?select=xchat_chat_count&user_id=eq.{quote(str(user_id), safe='')}&limit=1")
            if isinstance(rows, list) and rows:
                return max(0, int(rows[0].get("xchat_chat_count") or 0))
        except Exception as exc:
            logger.warning("get_user_xchat_chat_count rest failed: %s", exc)
    return 0


def save_user_xchat_chat_count(user_id: str, count: int) -> bool:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return False
    safe_count = max(0, int(count or 0))
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        INSERT INTO public.user_xchat_state (user_id, xchat_chat_count, updated_at)
                        VALUES (%s::uuid, %s, NOW())
                        ON CONFLICT (user_id) DO UPDATE
                          SET xchat_chat_count = EXCLUDED.xchat_chat_count,
                              updated_at = NOW();
                        """,
                        (user_id, safe_count),
                    )
                return True
    except Exception as exc:
        logger.warning("save_user_xchat_chat_count pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone
            _rest_request(
                "POST",
                "user_xchat_state?on_conflict=user_id",
                {
                    "user_id": user_id,
                    "xchat_chat_count": safe_count,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                prefer="resolution=merge-duplicates",
            )
            return True
        except Exception as exc:
            logger.warning("save_user_xchat_chat_count rest failed: %s", exc)
    return False


def get_user_yt_quota(user_id: str) -> Optional[tuple[float, int]]:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return None
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        "SELECT yt_window_start, yt_search_count FROM public.user_xchat_state WHERE user_id = %s::uuid LIMIT 1;",
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        return float(row.get("yt_window_start") or 0), int(row.get("yt_search_count") or 0)
                    return None
    except Exception as exc:
        logger.warning("get_user_yt_quota pg failed: %s", exc)
    return None


def save_user_yt_quota(user_id: str, window_start: float, count: int) -> bool:
    if not is_db_configured() or not _is_valid_uuid(user_id):
        return False
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        INSERT INTO public.user_xchat_state (user_id, yt_window_start, yt_search_count, updated_at)
                        VALUES (%s::uuid, %s, %s, NOW())
                        ON CONFLICT (user_id) DO UPDATE
                          SET yt_window_start = EXCLUDED.yt_window_start,
                              yt_search_count = EXCLUDED.yt_search_count,
                              updated_at = NOW();
                        """,
                        (user_id, float(window_start), int(count)),
                    )
                return True
    except Exception as exc:
        logger.warning("save_user_yt_quota pg failed: %s", exc)
    return False


def create_otp_challenge(
    challenge_id: str,
    email: str,
    otp_hash: str,
    ttl_seconds: int = 600,
    max_attempts: int = 5,
) -> bool:
    """Persist an OTP challenge hash server-side in public.otp_challenges."""
    if not is_db_configured() or not challenge_id or not email or not otp_hash:
        return False
    clean_email = email.strip().lower()
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute("DELETE FROM public.otp_challenges WHERE expires_at <= NOW() OR LOWER(email) = LOWER(%s);", (clean_email,))
                    cur.execute(
                        """
                        INSERT INTO public.otp_challenges (challenge_id, email, otp_hash, attempts, max_attempts, expires_at)
                        VALUES (%s, %s, %s, 0, %s, NOW() + make_interval(secs => %s));
                        """,
                        (challenge_id, clean_email, otp_hash, int(max_attempts), int(ttl_seconds)),
                    )
                return True
    except Exception as exc:
        logger.warning("create_otp_challenge pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timedelta, timezone

            now_iso = datetime.now(timezone.utc).isoformat()
            exp_iso = (datetime.now(timezone.utc) + timedelta(seconds=int(ttl_seconds))).isoformat()
            _rest_request("DELETE", f"otp_challenges?expires_at=lte.{quote(now_iso, safe='')}")
            _rest_request("DELETE", f"otp_challenges?email=eq.{quote(clean_email, safe='')}")
            _rest_request(
                "POST",
                "otp_challenges",
                {
                    "challenge_id": challenge_id,
                    "email": clean_email,
                    "otp_hash": otp_hash,
                    "attempts": 0,
                    "max_attempts": int(max_attempts),
                    "expires_at": exp_iso,
                },
                prefer="return=minimal",
            )
            return True
        except Exception as exc:
            logger.warning("create_otp_challenge rest failed: %s", exc)
    return False


def verify_and_consume_otp_challenge(
    challenge_id: str,
    email: str,
    expected_hash: str,
) -> Optional[bool]:
    """Verify server-side OTP hash, enforce expiry & attempt limit, and delete on success/exhaustion.

    Returns True on match, False on mismatch/expired/missing, or None if DB is unconfigured/unavailable.
    """
    if not is_db_configured():
        return None
    if not challenge_id or not email or not expected_hash:
        return False
    import hmac as _hmac

    clean_email = email.strip().lower()
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        SELECT challenge_id, email, otp_hash, attempts, max_attempts,
                               (expires_at <= NOW()) AS is_expired
                        FROM public.otp_challenges
                        WHERE challenge_id = %s
                        LIMIT 1;
                        """,
                        (challenge_id,),
                    )
                    row = cur.fetchone()
                    if not row:
                        return False
                    if row.get("is_expired") or str(row.get("email", "")).strip().lower() != clean_email:
                        cur.execute("DELETE FROM public.otp_challenges WHERE challenge_id = %s;", (challenge_id,))
                        return False
                    attempts = int(row.get("attempts") or 0)
                    max_attempts = int(row.get("max_attempts") or 5)
                    if attempts >= max_attempts:
                        cur.execute("DELETE FROM public.otp_challenges WHERE challenge_id = %s;", (challenge_id,))
                        return False
                    if _hmac.compare_digest(str(row.get("otp_hash", "")), expected_hash):
                        cur.execute("DELETE FROM public.otp_challenges WHERE challenge_id = %s;", (challenge_id,))
                        return True
                    new_attempts = attempts + 1
                    if new_attempts >= max_attempts:
                        cur.execute("DELETE FROM public.otp_challenges WHERE challenge_id = %s;", (challenge_id,))
                    else:
                        cur.execute(
                            "UPDATE public.otp_challenges SET attempts = %s WHERE challenge_id = %s;",
                            (new_attempts, challenge_id),
                        )
                    return False
    except Exception as exc:
        logger.warning("verify_and_consume_otp_challenge pg failed: %s", exc)
    if _is_rest_configured():
        try:
            from datetime import datetime, timezone

            rows = _rest_request(
                "GET",
                f"otp_challenges?challenge_id=eq.{quote(challenge_id, safe='')}&select=challenge_id,email,otp_hash,attempts,max_attempts,expires_at&limit=1",
            )
            if not rows:
                return False
            row = rows[0]
            exp_raw = str(row.get("expires_at") or "").replace("Z", "+00:00")
            is_expired = datetime.fromisoformat(exp_raw) <= datetime.now(timezone.utc)
            if is_expired or str(row.get("email", "")).strip().lower() != clean_email:
                _rest_request("DELETE", f"otp_challenges?challenge_id=eq.{quote(challenge_id, safe='')}")
                return False
            attempts = int(row.get("attempts") or 0)
            max_attempts = int(row.get("max_attempts") or 5)
            if attempts >= max_attempts:
                _rest_request("DELETE", f"otp_challenges?challenge_id=eq.{quote(challenge_id, safe='')}")
                return False
            if _hmac.compare_digest(str(row.get("otp_hash", "")), expected_hash):
                _rest_request("DELETE", f"otp_challenges?challenge_id=eq.{quote(challenge_id, safe='')}")
                return True
            new_attempts = attempts + 1
            if new_attempts >= max_attempts:
                _rest_request("DELETE", f"otp_challenges?challenge_id=eq.{quote(challenge_id, safe='')}")
            else:
                _rest_request(
                    "PATCH",
                    f"otp_challenges?challenge_id=eq.{quote(challenge_id, safe='')}",
                    {"attempts": new_attempts},
                    prefer="return=minimal",
                )
            return False
        except Exception as exc:
            logger.warning("verify_and_consume_otp_challenge rest failed: %s", exc)
    return None
