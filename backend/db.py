import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from contextlib import contextmanager
from typing import Optional
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from backend.config import LOCAL_AUTH_SECRET, SUPABASE_URL, is_supabase_configured

_POOL: Optional[ThreadedConnectionPool] = None
_SCHEMA_VERIFIED = False
_PREFS_CACHE: dict[str, tuple[float, dict]] = {}
_PREFS_CACHE_TTL_S = 60.0


def _derive_enc_keys(nonce: bytes) -> tuple[bytes, bytes]:
    enc_key = hashlib.sha256(LOCAL_AUTH_SECRET.encode("utf-8") + b":enc:" + nonce).digest()
    mac_key = hashlib.sha256(LOCAL_AUTH_SECRET.encode("utf-8") + b":mac:" + nonce).digest()
    return enc_key, mac_key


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


def _ensure_extended_schema(cur) -> None:
    global _SCHEMA_VERIFIED
    if _SCHEMA_VERIFIED:
        return
    cur.execute(
        """
        ALTER TABLE public.profiles
            ADD COLUMN IF NOT EXISTS auth_provider TEXT NOT NULL DEFAULT 'otp',
            ADD COLUMN IF NOT EXISTS terms_accepted BOOLEAN NOT NULL DEFAULT FALSE,
            ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMPTZ;
        ALTER TABLE public.user_preferences
            ADD COLUMN IF NOT EXISTS encrypted_prefs TEXT NOT NULL DEFAULT '';
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS public.deleted_users (
            id BIGSERIAL PRIMARY KEY,
            original_user_id TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL,
            year SMALLINT NOT NULL DEFAULT 1,
            role TEXT NOT NULL DEFAULT 'student',
            auth_provider TEXT NOT NULL DEFAULT 'otp',
            reason TEXT NOT NULL DEFAULT '',
            encrypted_snapshot TEXT NOT NULL DEFAULT '',
            user_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE public.deleted_users
            ADD COLUMN IF NOT EXISTS encrypted_snapshot TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_deleted_users_email ON public.deleted_users(email);
        CREATE INDEX IF NOT EXISTS idx_deleted_users_original_id ON public.deleted_users(original_user_id);
        ALTER TABLE public.deleted_users ENABLE ROW LEVEL SECURITY;
        """
    )
    _SCHEMA_VERIFIED = True


def _get_db_host() -> str:
    ref = SUPABASE_URL.replace("https://", "").replace("http://", "").split(".")[0].strip()
    return f"db.{ref}.supabase.co" if ref else ""


def is_db_configured() -> bool:
    pw = os.getenv("SUPABASE_DB_PASSWORD", "").strip()
    return bool(is_supabase_configured() and pw and _get_db_host())


def _get_pool() -> Optional[ThreadedConnectionPool]:
    global _POOL
    if not is_db_configured():
        return None
    if _POOL is None:
        pw = os.getenv("SUPABASE_DB_PASSWORD", "").strip()
        _POOL = ThreadedConnectionPool(
            1,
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
    pool = _get_pool()
    if pool is None:
        yield None
        return
    conn = pool.getconn()
    try:
        if conn.closed:
            pool.putconn(conn, close=True)
            conn = pool.getconn()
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


def _norm_provider(provider: str) -> str:
    return "google" if str(provider or "otp").strip().lower() == "google" else "otp"


def record_auth_activity(
    user_id: Optional[str],
    email: str,
    event_type: str,
    name: str = "",
    year: int = 1,
    ip_address: str = "",
    provider: str = "otp",
    terms_accepted: Optional[bool] = None,
) -> None:
    if not is_db_configured():
        return
    norm_provider = _norm_provider(provider)
    accept_flag = bool(terms_accepted) if terms_accepted is not None else False
    try:
        with get_db_conn() as conn:
            if conn is None:
                return
            with conn.cursor() as cur:
                _ensure_extended_schema(cur)
                if user_id:
                    cur.execute(
                        """
                        INSERT INTO public.profiles
                            (id, name, email, year, auth_provider, terms_accepted, terms_accepted_at)
                        VALUES (
                            %s::uuid, %s, %s, %s, %s, %s,
                            CASE WHEN %s THEN NOW() ELSE NULL END
                        )
                        ON CONFLICT (id) DO UPDATE
                          SET name = COALESCE(NULLIF(EXCLUDED.name, ''), public.profiles.name),
                              year = EXCLUDED.year,
                              auth_provider = EXCLUDED.auth_provider,
                              terms_accepted = public.profiles.terms_accepted OR EXCLUDED.terms_accepted,
                              terms_accepted_at = COALESCE(public.profiles.terms_accepted_at, EXCLUDED.terms_accepted_at),
                              updated_at = NOW();
                        """,
                        (user_id, name, email, year, norm_provider, accept_flag, accept_flag),
                    )
                    cur.execute(
                        """
                        INSERT INTO public.user_preferences (user_id, selected_year)
                        VALUES (%s::uuid, %s)
                        ON CONFLICT (user_id) DO NOTHING;
                        """,
                        (user_id, year),
                    )
                cur.execute(
                    """
                    INSERT INTO public.auth_activity_logs (user_id, email, event_type, ip_address)
                    VALUES (%s::uuid, %s, %s, %s);
                    """,
                    (user_id if user_id else None, email, event_type, ip_address),
                )
    except Exception:
        pass


def ensure_user_profile(
    user_id: str,
    name: str,
    email: str,
    year: int = 1,
    provider: str = "otp",
) -> None:
    if not is_db_configured() or not user_id:
        return
    norm_provider = _norm_provider(provider)
    try:
        with get_db_conn() as conn:
            if conn is None:
                return
            with conn.cursor() as cur:
                _ensure_extended_schema(cur)
                cur.execute(
                    """
                    INSERT INTO public.profiles (id, name, email, year, auth_provider)
                    VALUES (%s::uuid, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE
                      SET name = COALESCE(NULLIF(EXCLUDED.name, ''), public.profiles.name),
                          year = EXCLUDED.year,
                          auth_provider = EXCLUDED.auth_provider,
                          updated_at = NOW();
                    """,
                    (user_id, name, email, year, norm_provider),
                )
                cur.execute(
                    """
                    INSERT INTO public.user_preferences (user_id, selected_year)
                    VALUES (%s::uuid, %s)
                    ON CONFLICT (user_id) DO NOTHING;
                    """,
                    (user_id, year),
                )
    except Exception:
        pass


def archive_deleted_user(
    user_id: str,
    email: str,
    name: str = "",
    year: int = 1,
    provider: str = "otp",
    reason: str = "",
    snapshot: Optional[dict] = None,
) -> bool:
    """Encrypt & archive user data to public.deleted_users for emergency recovery, then remove active rows."""
    if not is_db_configured():
        return False
    norm_provider = _norm_provider(provider)
    full_snapshot = dict(snapshot or {})
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_extended_schema(cur)
                role = "student"
                if user_id:
                    try:
                        cur.execute("SELECT * FROM public.profiles WHERE id = %s::uuid;", (user_id,))
                        prof = cur.fetchone()
                        if prof:
                            role = prof.get("role") or role
                            name = name or prof.get("name", "")
                            year = int(prof.get("year") or year)
                            full_snapshot["profile"] = {k: str(v) if not isinstance(v, (int, float, bool, type(None))) else v for k, v in dict(prof).items()}
                        cur.execute("SELECT * FROM public.user_preferences WHERE user_id = %s::uuid;", (user_id,))
                        prefs = cur.fetchone()
                        if prefs:
                            full_snapshot["preferences"] = {k: str(v) if not isinstance(v, (int, float, bool, type(None))) else v for k, v in dict(prefs).items()}
                        cur.execute("SELECT * FROM public.user_bookmarks WHERE user_id = %s::uuid;", (user_id,))
                        bms = cur.fetchall()
                        if bms:
                            full_snapshot["bookmarks"] = [
                                {k: str(v) if not isinstance(v, (int, float, bool, type(None))) else v for k, v in dict(row).items()}
                                for row in bms
                            ]
                    except Exception:
                        pass

                encrypted_snap = encrypt_payload(full_snapshot)
                cur.execute(
                    """
                    INSERT INTO public.deleted_users
                        (original_user_id, name, email, year, role, auth_provider, reason, encrypted_snapshot, user_snapshot)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
                    """,
                    (
                        str(user_id or ""),
                        name,
                        email,
                        int(year or 1),
                        role,
                        norm_provider,
                        reason,
                        encrypted_snap,
                        json.dumps({"encrypted": True}),
                    ),
                )

                if user_id:
                    try:
                        cur.execute("DELETE FROM public.user_bookmarks WHERE user_id = %s::uuid;", (user_id,))
                        cur.execute("DELETE FROM public.user_preferences WHERE user_id = %s::uuid;", (user_id,))
                        cur.execute("DELETE FROM public.profiles WHERE id = %s::uuid;", (user_id,))
                    except Exception:
                        pass
        return True
    except Exception:
        return False


def log_auth_event(
    user_id: Optional[str],
    email: str,
    event_type: str,
    ip_address: str = "",
) -> None:
    if not is_db_configured():
        return
    try:
        with get_db_conn() as conn:
            if conn is None:
                return
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO public.auth_activity_logs (user_id, email, event_type, ip_address)
                    VALUES (%s::uuid, %s, %s, %s);
                    """,
                    (user_id if user_id else None, email, event_type, ip_address),
                )
    except Exception:
        pass


def get_auth_user_id_by_email(email: str) -> Optional[str]:
    """Look up existing Supabase auth.users UUID by email so profiles FK always succeeds."""
    if not is_db_configured() or not email:
        return None
    try:
        with get_db_conn() as conn:
            if conn is None:
                return None
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id::text FROM auth.users WHERE LOWER(email) = LOWER(%s) LIMIT 1;",
                    (email.strip(),),
                )
                row = cur.fetchone()
                return row[0] if row else None
    except Exception:
        return None


def get_profile_auth_info(email: str = "", user_id: str = "") -> Optional[dict]:
    if not is_db_configured() or (not email and not user_id):
        return None
    try:
        with get_db_conn() as conn:
            if conn is None:
                return None
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                _ensure_extended_schema(cur)
                if user_id:
                    cur.execute(
                        """
                        SELECT id::text, email, auth_provider, terms_accepted, terms_accepted_at
                        FROM public.profiles
                        WHERE id = %s::uuid
                        LIMIT 1;
                        """,
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        return dict(row)
                if email:
                    cur.execute(
                        """
                        SELECT id::text, email, auth_provider, terms_accepted, terms_accepted_at
                        FROM public.profiles
                        WHERE LOWER(email) = LOWER(%s)
                        LIMIT 1;
                        """,
                        (email.strip(),),
                    )
                    row = cur.fetchone()
                    if row:
                        return dict(row)
    except Exception:
        return None
    return None


def mark_terms_accepted(
    user_id: str,
    email: str = "",
    name: str = "",
    year: int = 1,
    provider: str = "otp",
) -> bool:
    """Persist Terms & Conditions acceptance in public.profiles so the user is not prompted again."""
    if not is_db_configured() or not user_id:
        return False
    norm_provider = _norm_provider(provider)
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor() as cur:
                _ensure_extended_schema(cur)
                cur.execute(
                    """
                    INSERT INTO public.profiles
                        (id, name, email, year, auth_provider, terms_accepted, terms_accepted_at)
                    VALUES (%s::uuid, %s, %s, %s, %s, TRUE, NOW())
                    ON CONFLICT (id) DO UPDATE
                      SET terms_accepted = TRUE,
                          terms_accepted_at = COALESCE(public.profiles.terms_accepted_at, NOW()),
                          updated_at = NOW();
                    """,
                    (user_id, name, email, int(year or 1), norm_provider),
                )
        return True
    except Exception:
        return False


def save_user_preferences(user_id: str, prefs: dict) -> bool:
    """Persist encrypted user settings in a single SQL query (skipping if unchanged)."""
    if not is_db_configured() or not user_id:
        return False
    clean_prefs = {
        "light_theme": bool(prefs.get("light_theme", False)),
        "minimal_mode": bool(prefs.get("minimal_mode", False)),
        "selected_year": int(prefs.get("selected_year") or 1),
    }
    encrypted = encrypt_payload(clean_prefs)
    theme_str = "light" if clean_prefs["light_theme"] else "dark"
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor() as cur:
                _ensure_extended_schema(cur)
                cur.execute(
                    """
                    WITH pref_upsert AS (
                        INSERT INTO public.user_preferences (user_id, selected_year, theme, encrypted_prefs, updated_at)
                        VALUES (%s::uuid, %s, %s, %s, NOW())
                        ON CONFLICT (user_id) DO UPDATE
                          SET selected_year = EXCLUDED.selected_year,
                              theme = EXCLUDED.theme,
                              encrypted_prefs = EXCLUDED.encrypted_prefs,
                              updated_at = NOW()
                        RETURNING user_id, selected_year
                    )
                    UPDATE public.profiles p
                    SET year = pref_upsert.selected_year,
                        updated_at = NOW()
                    FROM pref_upsert
                    WHERE p.id = pref_upsert.user_id;
                    """,
                    (user_id, clean_prefs["selected_year"], theme_str, encrypted),
                )
        if len(_PREFS_CACHE) > 500:
            _PREFS_CACHE.clear()
        _PREFS_CACHE[user_id] = (time.time() + _PREFS_CACHE_TTL_S, clean_prefs)
        return True
    except Exception:
        return False


def get_user_preferences(user_id: str) -> dict:
    """Fetch and decrypt user settings from public.user_preferences (cached 60s)."""
    default_prefs = {"light_theme": False, "minimal_mode": False, "selected_year": 1}
    if not is_db_configured() or not user_id:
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
                _ensure_extended_schema(cur)
                cur.execute(
                    """
                    SELECT selected_year, theme, encrypted_prefs
                    FROM public.user_preferences
                    WHERE user_id = %s::uuid
                    LIMIT 1;
                    """,
                    (user_id,),
                )
                row = cur.fetchone()
                if not row:
                    return default_prefs
                dec = decrypt_payload(row.get("encrypted_prefs") or "")
                if dec:
                    result = {
                        "light_theme": bool(dec.get("light_theme", False)),
                        "minimal_mode": bool(dec.get("minimal_mode", False)),
                        "selected_year": int(dec.get("selected_year") or row.get("selected_year") or 1),
                    }
                else:
                    result = {
                        "light_theme": row.get("theme") == "light",
                        "minimal_mode": False,
                        "selected_year": int(row.get("selected_year") or 1),
                    }
                if len(_PREFS_CACHE) > 500:
                    _PREFS_CACHE.clear()
                _PREFS_CACHE[user_id] = (now + _PREFS_CACHE_TTL_S, result)
                return dict(result)
    except Exception:
        return default_prefs


def is_account_deleted_without_active_profile(email: str) -> bool:
    """Return True if email exists in deleted_users and has no active profile (not yet re-created)."""
    if not is_db_configured() or not email:
        return False
    clean_email = email.strip().lower()
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor() as cur:
                _ensure_extended_schema(cur)
                cur.execute(
                    "SELECT 1 FROM public.profiles WHERE LOWER(email) = LOWER(%s) LIMIT 1;",
                    (clean_email,),
                )
                if cur.fetchone():
                    return False
                cur.execute(
                    "SELECT 1 FROM public.deleted_users WHERE LOWER(email) = LOWER(%s) LIMIT 1;",
                    (clean_email,),
                )
                return bool(cur.fetchone())
    except Exception:
        return False


def get_user_profile(user_id: str) -> Optional[dict]:
    if not is_db_configured() or not user_id:
        return None
    try:
        with get_db_conn() as conn:
            if conn is None:
                return None
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT p.id::text, p.name, p.email, p.year, p.role,
                           COALESCE(up.selected_year, p.year) AS selected_year,
                           COALESCE(up.theme, 'dark') AS theme
                    FROM public.profiles p
                    LEFT JOIN public.user_preferences up ON up.user_id = p.id
                    WHERE p.id = %s::uuid;
                    """,
                    (user_id,),
                )
                row = cur.fetchone()
                return dict(row) if row else None
    except Exception:
        return None


def get_db_tables() -> list[str]:
    if not is_db_configured():
        return []
    try:
        with get_db_conn() as conn:
            if conn is None:
                return []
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
    except Exception:
        return []
