import json
import os
from contextlib import contextmanager
from typing import Optional
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from backend.config import SUPABASE_URL, is_supabase_configured

_POOL: Optional[ThreadedConnectionPool] = None
_SCHEMA_VERIFIED = False


def _ensure_extended_schema(cur) -> None:
    global _SCHEMA_VERIFIED
    if _SCHEMA_VERIFIED:
        return
    cur.execute(
        """
        ALTER TABLE public.profiles
            ADD COLUMN IF NOT EXISTS auth_provider TEXT NOT NULL DEFAULT 'email',
            ADD COLUMN IF NOT EXISTS password_status TEXT NOT NULL DEFAULT 'Password Set',
            ADD COLUMN IF NOT EXISTS terms_accepted BOOLEAN NOT NULL DEFAULT FALSE,
            ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMPTZ;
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
            auth_provider TEXT NOT NULL DEFAULT 'email',
            password_status TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            user_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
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


def record_auth_activity(
    user_id: Optional[str],
    email: str,
    event_type: str,
    name: str = "",
    year: int = 1,
    ip_address: str = "",
    provider: str = "email",
    terms_accepted: Optional[bool] = None,
) -> None:
    if not is_db_configured():
        return
    norm_provider = "google" if str(provider).lower() == "google" else "email"
    pw_status = "Google Login" if norm_provider == "google" else "Password Set"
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
                            (id, name, email, year, auth_provider, password_status, terms_accepted, terms_accepted_at)
                        VALUES (
                            %s::uuid, %s, %s, %s, %s, %s, %s,
                            CASE WHEN %s THEN NOW() ELSE NULL END
                        )
                        ON CONFLICT (id) DO UPDATE
                          SET name = COALESCE(NULLIF(EXCLUDED.name, ''), public.profiles.name),
                              year = EXCLUDED.year,
                              auth_provider = CASE
                                  WHEN public.profiles.auth_provider = 'email' THEN 'email'
                                  ELSE EXCLUDED.auth_provider
                              END,
                              password_status = CASE
                                  WHEN public.profiles.password_status = 'Password Set' THEN 'Password Set'
                                  ELSE EXCLUDED.password_status
                              END,
                              terms_accepted = public.profiles.terms_accepted OR EXCLUDED.terms_accepted,
                              terms_accepted_at = COALESCE(public.profiles.terms_accepted_at, EXCLUDED.terms_accepted_at),
                              updated_at = NOW();
                        """,
                        (user_id, name, email, year, norm_provider, pw_status, accept_flag, accept_flag),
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
    provider: str = "email",
) -> None:
    if not is_db_configured() or not user_id:
        return
    norm_provider = "google" if str(provider).lower() == "google" else "email"
    pw_status = "Google Login" if norm_provider == "google" else "Password Set"
    try:
        with get_db_conn() as conn:
            if conn is None:
                return
            with conn.cursor() as cur:
                _ensure_extended_schema(cur)
                cur.execute(
                    """
                    INSERT INTO public.profiles (id, name, email, year, auth_provider, password_status)
                    VALUES (%s::uuid, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE
                      SET name = COALESCE(NULLIF(EXCLUDED.name, ''), public.profiles.name),
                          year = EXCLUDED.year,
                          auth_provider = CASE
                              WHEN public.profiles.auth_provider = 'email' THEN 'email'
                              ELSE EXCLUDED.auth_provider
                          END,
                          password_status = CASE
                              WHEN public.profiles.password_status = 'Password Set' THEN 'Password Set'
                              ELSE EXCLUDED.password_status
                          END,
                          updated_at = NOW();
                    """,
                    (user_id, name, email, year, norm_provider, pw_status),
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
    provider: str = "email",
    reason: str = "",
    snapshot: Optional[dict] = None,
) -> bool:
    """Archive user data to public.deleted_users for emergency recovery, then remove active rows."""
    if not is_db_configured():
        return False
    norm_provider = "google" if str(provider).lower() == "google" else "email"
    pw_status = "Google Login" if norm_provider == "google" else "Password Set"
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

                cur.execute(
                    """
                    INSERT INTO public.deleted_users
                        (original_user_id, name, email, year, role, auth_provider, password_status, reason, user_snapshot)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
                    """,
                    (
                        str(user_id or ""),
                        name,
                        email,
                        int(year or 1),
                        role,
                        norm_provider,
                        pw_status,
                        reason,
                        json.dumps(full_snapshot),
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
                        SELECT id::text, email, auth_provider, password_status, terms_accepted, terms_accepted_at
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
                        SELECT id::text, email, auth_provider, password_status, terms_accepted, terms_accepted_at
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
    provider: str = "google",
) -> bool:
    """Persist Terms & Conditions acceptance in public.profiles so the user is not prompted again."""
    if not is_db_configured() or not user_id:
        return False
    norm_provider = "google" if str(provider).lower() == "google" else "email"
    pw_status = "Google Login" if norm_provider == "google" else "Password Set"
    try:
        with get_db_conn() as conn:
            if conn is None:
                return False
            with conn.cursor() as cur:
                _ensure_extended_schema(cur)
                cur.execute(
                    """
                    INSERT INTO public.profiles
                        (id, name, email, year, auth_provider, password_status, terms_accepted, terms_accepted_at)
                    VALUES (%s::uuid, %s, %s, %s, %s, %s, TRUE, NOW())
                    ON CONFLICT (id) DO UPDATE
                      SET terms_accepted = TRUE,
                          terms_accepted_at = COALESCE(public.profiles.terms_accepted_at, NOW()),
                          updated_at = NOW();
                    """,
                    (user_id, name, email, int(year or 1), norm_provider, pw_status),
                )
        return True
    except Exception:
        return False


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
