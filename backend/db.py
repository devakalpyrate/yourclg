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
            google_login BOOLEAN NOT NULL DEFAULT FALSE,
            year SMALLINT NOT NULL DEFAULT 1 CHECK (year BETWEEN 1 AND 4),
            terms_accepted BOOLEAN NOT NULL DEFAULT FALSE,
            terms_accepted_at TIMESTAMPTZ,
            encrypted_prefs TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_users_email ON public.users (LOWER(email));
        CREATE TABLE IF NOT EXISTS public.deleted_users (
            id BIGSERIAL PRIMARY KEY,
            original_user_id TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL,
            google_login BOOLEAN NOT NULL DEFAULT FALSE,
            year SMALLINT NOT NULL DEFAULT 1,
            reason TEXT NOT NULL DEFAULT '',
            encrypted_snapshot TEXT NOT NULL DEFAULT '',
            deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_deleted_users_email ON public.deleted_users (LOWER(email));
        CREATE INDEX IF NOT EXISTS idx_deleted_users_original_id ON public.deleted_users (original_user_id);
        ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.deleted_users ENABLE ROW LEVEL SECURITY;
        """
    )
    _SCHEMA_VERIFIED = True


def upsert_user_on_login(
    email: str,
    name: str,
    google_login: bool,
    year: int = 1,
) -> Optional[dict]:
    """Create or update user in public.users. Preserves google_login from first login."""
    if not is_db_configured() or not email:
        return None
    clean_email = email.strip().lower()
    clean_name = (name or clean_email.split("@")[0]).strip()[:80]
    clean_year = max(1, min(4, int(year or 1)))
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
                      SET name = COALESCE(NULLIF(EXCLUDED.name, ''), public.users.name),
                          updated_at = NOW()
                    RETURNING id::text, name, email, google_login, year, terms_accepted, encrypted_prefs;
                    """,
                    (clean_name, clean_email, bool(google_login), clean_year),
                )
                row = cur.fetchone()
                return dict(row) if row else None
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
                _ensure_two_table_schema(cur)
                if user_id:
                    cur.execute(
                        """
                        SELECT id::text, name, email, google_login, year, terms_accepted, terms_accepted_at
                        FROM public.users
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
                        SELECT id::text, name, email, google_login, year, terms_accepted, terms_accepted_at
                        FROM public.users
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
    except Exception:
        return False


def save_user_preferences(user_id: str, prefs: dict) -> bool:
    """Persist encrypted user settings directly in public.users in a single SQL query."""
    if not is_db_configured() or not user_id:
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
    except Exception:
        return False


def get_user_preferences(user_id: str) -> dict:
    """Fetch and decrypt user settings from public.users (cached 60s)."""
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
    except Exception:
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
                cur.execute(
                    """
                    INSERT INTO public.deleted_users
                        (original_user_id, name, email, google_login, year, reason, encrypted_snapshot)
                    VALUES (%s, %s, %s, %s, %s, %s, %s);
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
