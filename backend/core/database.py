import json
import logging
import os
import time
import urllib.request
import uuid
from contextlib import contextmanager
from typing import Optional

from psycopg2.pool import ThreadedConnectionPool

from backend.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL, is_supabase_configured

logger = logging.getLogger("btechx.db")

_POOL: Optional[ThreadedConnectionPool] = None
_PG_FAIL_UNTIL: float = 0.0
_SCHEMA_VERIFIED = False


def _is_valid_uuid(val: str) -> bool:
    try:
        uuid.UUID(str(val).strip())
        return True
    except Exception:
        return False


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
        "Content-Type": "application/json",
    }
    if not SUPABASE_SERVICE_ROLE_KEY.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {SUPABASE_SERVICE_ROLE_KEY}"
    if prefer:
        headers["Prefer"] = prefer
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    last_exc: Optional[Exception] = None
    for attempt in range(2):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except Exception as exc:
            last_exc = exc
            if attempt == 0 and any(tok in str(exc).lower() for tok in ("timed out", "handshake", "eof", "reset", "temporary")):
                time.sleep(0.35)
                continue
            raise
    if last_exc:
        raise last_exc


def _get_pool() -> Optional[ThreadedConnectionPool]:
    global _POOL
    if not _is_pg_configured():
        return None
    if _POOL is None:
        dsn = _get_db_url()
        max_conns = 6 if os.getenv("VERCEL") else 16
        min_conns = 0 if os.getenv("VERCEL") else 1
        if dsn:
            _POOL = ThreadedConnectionPool(
                min_conns,
                max_conns,
                dsn=dsn,
                sslmode="require",
                connect_timeout=8,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
            )
        else:
            pw = os.getenv("SUPABASE_DB_PASSWORD", "").strip()
            _POOL = ThreadedConnectionPool(
                min_conns,
                max_conns,
                host=_get_db_host(),
                port=5432,
                dbname="postgres",
                user="postgres",
                password=pw,
                sslmode="require",
                connect_timeout=8,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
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
        try:
            conn = pool.getconn()
        except Exception as exc:
            if "exhausted" in str(exc).lower():
                time.sleep(0.15)
                conn = pool.getconn()
            else:
                raise
        if conn.closed:
            pool.putconn(conn, close=True)
            conn = pool.getconn()
    except Exception as exc:
        if "exhausted" not in str(exc).lower():
            _PG_FAIL_UNTIL = time.time() + 30.0
        raise
    broken = False
    try:
        yield conn
        conn.commit()
    except Exception as exc:
        err_msg = str(exc).lower()
        if any(tok in err_msg for tok in ("closed", "eof", "ssl error", "terminated", "connection reset")):
            broken = True
        try:
            conn.rollback()
        except Exception:
            broken = True
        raise
    finally:
        try:
            pool.putconn(conn, close=broken or bool(conn.closed))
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
            is_public BOOLEAN NOT NULL DEFAULT FALSE,
            encrypted_prefs TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS phone TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS college_name TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS course TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS branch TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS email_hash TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.users ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT FALSE;
        ALTER TABLE public.users ALTER COLUMN year DROP NOT NULL;
        ALTER TABLE public.users ALTER COLUMN year SET DEFAULT NULL;
        CREATE INDEX IF NOT EXISTS idx_users_email ON public.users (LOWER(email));
        CREATE INDEX IF NOT EXISTS idx_users_email_hash ON public.users (email_hash);
        CREATE INDEX IF NOT EXISTS idx_users_is_public ON public.users (is_public);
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
            purge_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days')
        );
        ALTER TABLE public.deleted_users ADD COLUMN IF NOT EXISTS purge_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days');
        ALTER TABLE public.deleted_users ADD COLUMN IF NOT EXISTS email_hash TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_deleted_users_email ON public.deleted_users (LOWER(email));
        CREATE INDEX IF NOT EXISTS idx_deleted_users_email_hash ON public.deleted_users (email_hash);
        CREATE INDEX IF NOT EXISTS idx_deleted_users_original_id ON public.deleted_users (original_user_id);
        CREATE INDEX IF NOT EXISTS idx_deleted_users_purge_at ON public.deleted_users (purge_at);
        ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.deleted_users ENABLE ROW LEVEL SECURITY;
        CREATE TABLE IF NOT EXISTS public.user_xchat_state (
            user_id UUID PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
            xchat_msg_count INTEGER NOT NULL DEFAULT 0,
            xchat_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
            xchat_chat_count INTEGER NOT NULL DEFAULT 0,
            yt_search_count INTEGER NOT NULL DEFAULT 0,
            yt_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
            encrypted_drive_token TEXT NOT NULL DEFAULT '',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE public.user_xchat_state ADD COLUMN IF NOT EXISTS xchat_chat_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE public.user_xchat_state ADD COLUMN IF NOT EXISTS yt_search_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE public.user_xchat_state ADD COLUMN IF NOT EXISTS yt_window_start DOUBLE PRECISION NOT NULL DEFAULT 0;
        ALTER TABLE public.user_xchat_state ENABLE ROW LEVEL SECURITY;
        CREATE TABLE IF NOT EXISTS public.otp_challenges (
            challenge_id TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            otp_hash TEXT NOT NULL,
            attempts SMALLINT NOT NULL DEFAULT 0,
            max_attempts SMALLINT NOT NULL DEFAULT 5,
            expires_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_otp_challenges_email ON public.otp_challenges (LOWER(email));
        CREATE INDEX IF NOT EXISTS idx_otp_challenges_expires_at ON public.otp_challenges (expires_at);
        ALTER TABLE public.otp_challenges ENABLE ROW LEVEL SECURITY;
        CREATE TABLE IF NOT EXISTS public.email_quota_guard (
            email_hash TEXT PRIMARY KEY,
            xchat_msg_count INTEGER NOT NULL DEFAULT 0,
            xchat_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
            yt_search_count INTEGER NOT NULL DEFAULT 0,
            yt_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE public.email_quota_guard ENABLE ROW LEVEL SECURITY;
        CREATE TABLE IF NOT EXISTS public.research_papers (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            author_user_id UUID REFERENCES public.users(id) ON DELETE SET NULL,
            author_name TEXT NOT NULL DEFAULT 'BTechX Student',
            uploaded_by_name TEXT NOT NULL DEFAULT 'BTechX Student',
            drive_file_id TEXT NOT NULL,
            file_name TEXT NOT NULL DEFAULT 'paper.pdf',
            file_size_bytes BIGINT NOT NULL DEFAULT 0,
            storage_path TEXT NOT NULL DEFAULT '',
            view_url TEXT NOT NULL DEFAULT '',
            download_url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'published',
            reports_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE public.research_papers ADD COLUMN IF NOT EXISTS uploaded_by_name TEXT NOT NULL DEFAULT 'BTechX Student';
        ALTER TABLE public.research_papers ADD COLUMN IF NOT EXISTS storage_path TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.research_papers ADD COLUMN IF NOT EXISTS view_url TEXT NOT NULL DEFAULT '';
        ALTER TABLE public.research_papers ADD COLUMN IF NOT EXISTS download_url TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_research_papers_status_created ON public.research_papers (status, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_research_papers_author_user_id ON public.research_papers (author_user_id);
        CREATE UNIQUE INDEX IF NOT EXISTS uidx_research_papers_drive_file_id ON public.research_papers (drive_file_id);
        ALTER TABLE public.research_papers ENABLE ROW LEVEL SECURITY;
        GRANT USAGE ON SCHEMA public TO service_role;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.users, public.deleted_users, public.user_xchat_state, public.otp_challenges, public.email_quota_guard, public.research_papers TO service_role;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO service_role;
        """
    )
    _SCHEMA_VERIFIED = True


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
