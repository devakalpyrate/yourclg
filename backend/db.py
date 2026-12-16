import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
import uuid
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import Optional
from urllib.parse import quote
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.config import DATA_ENCRYPTION_KEY, LOCAL_AUTH_SECRET, SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL, is_supabase_configured

logger = logging.getLogger("btechx.db")


def _is_valid_uuid(val: str) -> bool:
    try:
        uuid.UUID(str(val).strip())
        return True
    except Exception:
        return False

_POOL: Optional[ThreadedConnectionPool] = None
_PG_FAIL_UNTIL: float = 0.0
_SCHEMA_VERIFIED = False
_PREFS_CACHE: dict[str, tuple[float, dict]] = {}
_PREFS_CACHE_TTL_S = 60.0


def _derive_enc_keys(nonce: bytes) -> tuple[bytes, bytes]:
    enc_key = hashlib.sha256(LOCAL_AUTH_SECRET.encode("utf-8") + b":enc:" + nonce).digest()
    mac_key = hashlib.sha256(LOCAL_AUTH_SECRET.encode("utf-8") + b":mac:" + nonce).digest()
    return enc_key, mac_key


def _get_aes256_key() -> bytes:
    """Return a 32-byte AES-256 key from DATA_ENCRYPTION_KEY (with dev fallback)."""
    raw = DATA_ENCRYPTION_KEY
    if raw:
        if len(raw) == 64:
            try:
                return bytes.fromhex(raw)
            except ValueError:
                pass
        try:
            decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
            if len(decoded) == 32:
                return decoded
        except Exception:
            pass
    seed = raw or LOCAL_AUTH_SECRET
    return hashlib.sha256(seed.encode("utf-8")).digest()


def encrypt_phone(phone: str) -> str:
    """Encrypt a phone number using AES-256-GCM with a random 96-bit nonce."""
    clean = (phone or "").strip()[:20]
    if not clean:
        return ""
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_get_aes256_key()).encrypt(nonce, clean.encode("utf-8"), None)
    return "aes256gcm." + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt_phone(stored: str) -> str:
    """Decrypt an AES-256-GCM encrypted phone number (passes through legacy plain text)."""
    val = (stored or "").strip()
    if not val:
        return ""
    if not val.startswith("aes256gcm."):
        return val
    try:
        blob = base64.urlsafe_b64decode(val[len("aes256gcm.") :].encode("ascii"))
        if len(blob) <= 12:
            return ""
        nonce, ct = blob[:12], blob[12:]
        return AESGCM(_get_aes256_key()).decrypt(nonce, ct, None).decode("utf-8")
    except Exception:
        return ""


def _decode_user_row(row: Optional[dict]) -> Optional[dict]:
    if not row:
        return None
    out = dict(row)
    out["phone"] = decrypt_phone(str(out.get("phone") or ""))
    return out


def encrypt_payload(data: dict) -> str:
    """Encrypt a JSON-serializable dict using authenticated stream encryption."""
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_enc_keys(nonce)
    stream = bytearray()
    counter = 0
    while len(stream) < len(raw):
        stream.extend(hashlib.sha256(enc_key + counter.to_bytes(4, "big")).digest())
        counter += 1
    cipher = bytes(b ^ stream[i] for i, b in enumerate(raw))
    b64_nonce = base64.urlsafe_b64encode(nonce).decode("ascii")
    b64_cipher = base64.urlsafe_b64encode(cipher).decode("ascii")
    tag = hmac.new(mac_key, f"v1.{b64_nonce}.{b64_cipher}".encode("ascii"), hashlib.sha256).hexdigest()
    return f"v1.{b64_nonce}.{b64_cipher}.{tag}"


def decrypt_payload(token: str) -> Optional[dict]:
    """Verify HMAC tag and decrypt an authenticated payload."""
    if not token or not token.startswith("v1."):
        return None
    parts = token.split(".")
    if len(parts) != 4:
        return None
    _, b64_nonce, b64_cipher, tag = parts
    try:
        nonce = base64.urlsafe_b64decode(b64_nonce.encode("ascii"))
        cipher = base64.urlsafe_b64decode(b64_cipher.encode("ascii"))
        enc_key, mac_key = _derive_enc_keys(nonce)
        expected_tag = hmac.new(
            mac_key, f"v1.{b64_nonce}.{b64_cipher}".encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_tag, tag):
            return None
        stream = bytearray()
        counter = 0
        while len(stream) < len(cipher):
            stream.extend(hashlib.sha256(enc_key + counter.to_bytes(4, "big")).digest())
            counter += 1
        raw = bytes(b ^ stream[i] for i, b in enumerate(cipher))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _get_db_url() -> str:
    return (os.getenv("SUPABASE_DB_URL", "") or os.getenv("DATABASE_URL", "")).strip()


def _get_db_host() -> str:
    ref = SUPABASE_URL.replace("https://", "").replace("http://", "").split(".")[0].strip()
    return f"db.{ref}.supabase.co" if ref else ""


def is_db_configured() -> bool:
    if _get_db_url():
        return True
    pw = os.getenv("SUPABASE_DB_PASSWORD", "").strip()
    if is_supabase_configured() and pw and _get_db_host():
        return True
    return bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY)


def _is_pg_configured() -> bool:
    if _get_db_url():
        return True
    # Vercel serverless is IPv4-only; db.<ref>.supabase.co is IPv6-only.
    # If REST service role is available on Vercel without a pooler URL, skip 5s IPv6 timeout.
    if os.getenv("VERCEL") and _is_rest_configured():
        return False
    pw = os.getenv("SUPABASE_DB_PASSWORD", "").strip()
    return bool(is_supabase_configured() and pw and _get_db_host())


def _is_rest_configured() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY)


def _rest_request(
    method: str,
    path: str,
    payload: Optional[dict] = None,
    prefer: str = "",
):
    if not _is_rest_configured():
        return None
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/{path.lstrip('/')}"
    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=6) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else None


def _get_pool() -> Optional[ThreadedConnectionPool]:
    global _POOL
    if not _is_pg_configured():
        return None
    if _POOL is None:
        dsn = _get_db_url()
        if dsn:
            _POOL = ThreadedConnectionPool(
                0,
                5,
                dsn=dsn,
                sslmode="require",
                connect_timeout=5,
            )
        else:
            pw = os.getenv("SUPABASE_DB_PASSWORD", "").strip()
            _POOL = ThreadedConnectionPool(
                0,
                5,
                host=_get_db_host(),
                port=5432,
                dbname="postgres",
                user="postgres",
                password=pw,
                sslmode="require",
                connect_timeout=5,
            )
    return _POOL


@contextmanager
def get_db_conn():
    global _PG_FAIL_UNTIL
    if time.time() < _PG_FAIL_UNTIL:
        yield None
        return
    pool = _get_pool()
    if pool is None:
        yield None
        return
    try:
        conn = pool.getconn()
        if conn.closed:
            pool.putconn(conn, close=True)
            conn = pool.getconn()
    except Exception:
        _PG_FAIL_UNTIL = time.time() + 30.0
        raise
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            pool.putconn(conn)
        except Exception:
            pass


def _ensure_two_table_schema(cur) -> None:
    global _SCHEMA_VERIFIED
    if _SCHEMA_VERIFIED:
        return
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS public.users (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL DEFAULT '',
            college_name TEXT NOT NULL DEFAULT '',
            course TEXT NOT NULL DEFAULT '',
            branch TEXT NOT NULL DEFAULT '',
            google_login BOOLEAN NOT NULL DEFAULT FALSE,
            year SMALLINT DEFAULT NULL CHECK (year IS NULL OR year BETWEEN 1 AND 4),
            terms_accepted BOOLEAN NOT NULL DEFAULT FALSE,
            terms_accepted_at TIMESTAMPTZ,
            encrypted_prefs TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS phone TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS college_name TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS course TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS branch TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
        ALTER TABLE public.users ALTER COLUMN year DROP NOT NULL;
        ALTER TABLE public.users ALTER COLUMN year SET DEFAULT NULL;
        CREATE INDEX IF NOT EXISTS idx_users_email ON public.users (LOWER(email));
        CREATE UNIQUE INDEX IF NOT EXISTS uidx_users_lower_email ON public.users (LOWER(email));
        CREATE TABLE IF NOT EXISTS public.deleted_users (
            id BIGSERIAL PRIMARY KEY,
            original_user_id TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL,
            google_login BOOLEAN NOT NULL DEFAULT FALSE,
            year SMALLINT NOT NULL DEFAULT 1,
            reason TEXT NOT NULL DEFAULT '',
            encrypted_snapshot TEXT NOT NULL DEFAULT '',
            deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            purge_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '30 days')
        );
        ALTER TABLE public.deleted_users ADD COLUMN IF NOT EXISTS purge_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '30 days');
        CREATE INDEX IF NOT EXISTS idx_deleted_users_email ON public.deleted_users (LOWER(email));
        CREATE INDEX IF NOT EXISTS idx_deleted_users_original_id ON public.deleted_users (original_user_id);
        CREATE INDEX IF NOT EXISTS idx_deleted_users_purge_at ON public.deleted_users (purge_at);
        ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.deleted_users ENABLE ROW LEVEL SECURITY;
        CREATE TABLE IF NOT EXISTS public.user_xchat_state (
            user_id UUID PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
            xchat_msg_count INTEGER NOT NULL DEFAULT 0,
            xchat_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
            encrypted_drive_token TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE public.user_xchat_state ENABLE ROW LEVEL SECURITY;
        """
    )
    _SCHEMA_VERIFIED = True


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
    clean_name = (name or clean_email.split("@")[0]).strip()[:80]
    clean_year = max(1, min(4, int(year))) if year in (1, 2, 3, 4, "1", "2", "3", "4") else None
    try:
        with get_db_conn() as conn:
            if conn is None:
                return None
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_two_table_schema(cur)
                cur.execute(
                    """
                    INSERT INTO public.users (name, email, google_login, year)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (email) DO UPDATE
                      SET name = COALESCE(NULLIF(public.users.name, ''), EXCLUDED.name),
                          last_login_at = NOW(),
                          updated_at = NOW()
                    RETURNING id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted, encrypted_prefs;
                    """,
                    (clean_name, clean_email, bool(google_login), clean_year),
                )
                row = cur.fetchone()
                return _decode_user_row(row)
    except Exception as exc:
        logger.warning("upsert_user_on_login pg failed: %s", exc)
    if _is_rest_configured():
        try:
            q_email = quote(clean_email, safe="")
            existing = _rest_request(
                "GET",
                f"users?select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted,encrypted_prefs&email=ilike.{q_email}&limit=1",
            )
            if isinstance(existing, list) and existing:
                row = existing[0]
                if not (row.get("name") or "").strip() and clean_name:
                    _rest_request(
                        "PATCH",
                        f"users?id=eq.{quote(str(row['id']), safe='')}",
                        {"name": clean_name},
                    )
                    row["name"] = clean_name
                return _decode_user_row(row)
            created = _rest_request(
                "POST",
                "users?select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted,encrypted_prefs",
                {
                    "name": clean_name,
                    "email": clean_email,
                    "google_login": bool(google_login),
                    "year": clean_year,
                },
                prefer="return=representation",
            )
            if isinstance(created, list) and created:
                return _decode_user_row(created[0])
        except Exception as exc:
            logger.warning("upsert_user_on_login rest failed: %s", exc)
    return None


def get_profile_auth_info(email: str = "", user_id: str = "") -> Optional[dict]:
    if not is_db_configured() or (not email and not user_id):
        return None
    try:
        with get_db_conn() as conn:
            if conn is None:
                return None
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_two_table_schema(cur)
                if user_id and _is_valid_uuid(user_id):
                    cur.execute(
                        """
                        SELECT id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted, terms_accepted_at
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
                    cur.execute(
                        """
                        SELECT id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted, terms_accepted_at
                        FROM public.users
                        WHERE LOWER(email) = LOWER(%s)
                        LIMIT 1;
                        """,
                        (email.strip(),),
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
                    f"users?select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted,terms_accepted_at&id=eq.{quote(str(user_id), safe='')}&limit=1",
                )
                if isinstance(rows, list) and rows:
                    return _decode_user_row(rows[0])
            if email:
                rows = _rest_request(
                    "GET",
                    f"users?select=id,name,email,phone,college_name,course,branch,google_login,year,terms_accepted,terms_accepted_at&email=ilike.{quote(email.strip(), safe='')}&limit=1",
                )
                if isinstance(rows, list) and rows:
                    return _decode_user_row(rows[0])
        except Exception as exc:
            logger.warning("get_profile_auth_info rest failed: %s", exc)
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
                    cur.execute(
                        "SELECT id::text, FLOOR(EXTRACT(EPOCH FROM created_at) * 1000)::bigint FROM public.users WHERE LOWER(email) = LOWER(%s) LIMIT 1;",
                        (clean_email,),
                    )
                    r = cur.fetchone()
                    if r:
                        out["user_id"] = str(r[0])
                        out["created_at_ms"] = int(r[1] or 0)
                if clean_email:
                    cur.execute(
                        "SELECT COALESCE(FLOOR(EXTRACT(EPOCH FROM MAX(deleted_at)) * 1000)::bigint, 0) FROM public.deleted_users WHERE LOWER(email) = LOWER(%s);",
                        (clean_email,),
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
    clean_name = (name or clean_email.split("@")[0] or "Student").strip()[:80]
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor() as cur:
                _ensure_two_table_schema(cur)
                if clean_email:
                    cur.execute(
                        """
                        INSERT INTO public.users (name, email, google_login, year, terms_accepted, terms_accepted_at)
                        VALUES (%s, %s, %s, %s, TRUE, NOW())
                        ON CONFLICT (email) DO UPDATE
                          SET terms_accepted = TRUE,
                              terms_accepted_at = COALESCE(public.users.terms_accepted_at, NOW()),
                              updated_at = NOW();
                        """,
                        (clean_name, clean_email, bool(google_login), max(1, min(4, int(year or 1)))),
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
                    f"users?select=id,terms_accepted_at&email=ilike.{quote(clean_email, safe='')}&limit=1",
                )
                if isinstance(existing, list) and existing:
                    row = existing[0]
                    _rest_request(
                        "PATCH",
                        f"users?id=eq.{quote(str(row['id']), safe='')}",
                        {
                            "terms_accepted": True,
                            "terms_accepted_at": row.get("terms_accepted_at") or now_iso,
                            "updated_at": now_iso,
                        },
                    )
                else:
                    _rest_request(
                        "POST",
                        "users",
                        {
                            "name": clean_name,
                            "email": clean_email,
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
    clean_name = (name or "").strip()[:80]
    clean_year = max(1, min(4, int(year))) if year in (1, 2, 3, 4, "1", "2", "3", "4") else None
    clean_phone = (phone or "").strip()[:20]
    enc_phone = encrypt_phone(clean_phone)
    clean_college = (college_name or "").strip()[:120]
    clean_course = (course or "").strip()[:80]
    clean_branch = (branch or "").strip()[:80]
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
                            updated_at = NOW()
                        WHERE LOWER(email) = LOWER(%s)
                        RETURNING id::text, name, email, phone, college_name, course, branch, google_login, year, terms_accepted;
                        """,
                        (clean_name, clean_year, enc_phone, clean_college, clean_course, clean_branch, clean_email),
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
                        (clean_name, clean_year, enc_phone, clean_college, clean_course, clean_branch, user_id),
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
                "college_name": clean_college,
                "course": clean_course,
                "branch": clean_branch,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            if clean_name:
                patch_data["name"] = clean_name
            filter_q = f"email=ilike.{quote(clean_email, safe='')}" if clean_email else f"id=eq.{quote(str(user_id), safe='')}"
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
    """Persist encrypted user settings directly in public.users in a single SQL query."""
    if not is_db_configured() or not user_id or not _is_valid_uuid(user_id):
        return False
    clean_prefs = {
        "light_theme": bool(prefs.get("light_theme", False)),
        "minimal_mode": bool(prefs.get("minimal_mode", False)),
        "selected_year": int(prefs.get("selected_year") or 1),
    }
    encrypted = encrypt_payload(clean_prefs)
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor() as cur:
                _ensure_two_table_schema(cur)
                cur.execute(
                    """
                    UPDATE public.users
                    SET year = %s,
                        encrypted_prefs = %s,
                        updated_at = NOW()
                    WHERE id = %s::uuid;
                    """,
                    (clean_prefs["selected_year"], encrypted, user_id),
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
    default_prefs = {"light_theme": False, "minimal_mode": False, "selected_year": 1}
    if not is_db_configured() or not user_id or not _is_valid_uuid(user_id):
        return default_prefs
    now = time.time()
    cached = _PREFS_CACHE.get(user_id)
    if cached and now < cached[0]:
        return dict(cached[1])
    try:
        with get_db_conn() as conn:
            if conn is None:
                return default_prefs
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_two_table_schema(cur)
                cur.execute(
                    """
                    SELECT year, encrypted_prefs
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
                f"users?select=year,encrypted_prefs&id=eq.{quote(str(user_id), safe='')}&limit=1",
            )
            if isinstance(rows, list) and rows:
                row = rows[0]
                dec = decrypt_payload(row.get("encrypted_prefs") or "")
                result = {
                    "light_theme": bool(dec.get("light_theme", False)) if dec else False,
                    "minimal_mode": bool(dec.get("minimal_mode", False)) if dec else False,
                    "selected_year": int((dec.get("selected_year") if dec else None) or row.get("year") or 1),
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
    """Encrypt & archive user into public.deleted_users, then delete from public.users."""
    if not is_db_configured():
        return False
    clean_email = (email or "").strip().lower()
    full_snapshot = dict(snapshot or {})
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_two_table_schema(cur)
                cur.execute(
                    "SELECT * FROM public.users WHERE LOWER(email) = LOWER(%s) LIMIT 1;",
                    (clean_email,),
                )
                row = cur.fetchone()
                if row:
                    user_id = str(row["id"])
                    name = name or row.get("name", "")
                    year = int(row.get("year") or year)
                    google_login = bool(row.get("google_login", google_login))
                    full_snapshot["user_row"] = {
                        k: str(v) if not isinstance(v, (int, float, bool, type(None))) else v
                        for k, v in dict(row).items()
                    }

                encrypted_snap = encrypt_payload(full_snapshot)
                cur.execute("DELETE FROM public.deleted_users WHERE purge_at <= NOW();")
                if user_id and _is_valid_uuid(user_id):
                    cur.execute(
                        "DELETE FROM public.user_xchat_state WHERE user_id = %s::uuid;",
                        (str(user_id),),
                    )
                cur.execute(
                    """
                    INSERT INTO public.deleted_users
                        (original_user_id, name, email, google_login, year, reason, encrypted_snapshot, purge_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, NOW() + INTERVAL '30 days');
                    """,
                    (
                        str(user_id or ""),
                        name,
                        clean_email,
                        bool(google_login),
                        int(year or 1),
                        reason,
                        encrypted_snap,
                    ),
                )
                cur.execute(
                    "DELETE FROM public.users WHERE LOWER(email) = LOWER(%s);",
                    (clean_email,),
                )
        _PREFS_CACHE.pop(str(user_id), None)
        return True
    except Exception:
        return False


def get_db_tables() -> list[str]:
    if not is_db_configured():
        return []
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename;"
                    )
                    return [str(r[0]) for r in cur.fetchall()]
    except Exception as exc:
        logger.warning("get_db_tables pg failed: %s", exc)
    return []


def _is_valid_uuid(val: str) -> bool:
    import re as _re
    return bool(_re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", str(val or "").strip()))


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
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT table_name
                        FROM information_schema.tables
                        WHERE table_schema = 'public'
                        ORDER BY table_name;
                        """
                    )
                    return [r[0] for r in cur.fetchall()]
    except Exception as exc:
        logger.warning("get_db_tables pg failed: %s", exc)
    if _is_rest_configured():
        try:
            rows = _rest_request("GET", "users?select=id&limit=1")
            if isinstance(rows, list):
                return ["users", "deleted_users"]
        except Exception as exc:
            logger.warning("get_db_tables rest failed: %s", exc)
    return []


def _is_valid_uuid(val: str) -> bool:
    import re as _re
    return bool(_re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", str(val or "").strip()))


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
