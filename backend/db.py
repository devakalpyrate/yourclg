import os
from contextlib import contextmanager
from typing import Optional
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from backend.config import SUPABASE_URL, is_supabase_configured

_POOL: Optional[ThreadedConnectionPool] = None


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
) -> None:
    if not is_db_configured():
        return
    try:
        with get_db_conn() as conn:
            if conn is None:
                return
            with conn.cursor() as cur:
                if user_id:
                    cur.execute(
                        """
                        INSERT INTO public.profiles (id, name, email, year)
                        VALUES (%s::uuid, %s, %s, %s)
                        ON CONFLICT (id) DO UPDATE
                          SET name = COALESCE(NULLIF(EXCLUDED.name, ''), public.profiles.name),
                              year = EXCLUDED.year,
                              updated_at = NOW();
                        """,
                        (user_id, name, email, year),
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


def ensure_user_profile(user_id: str, name: str, email: str, year: int = 1) -> None:
    if not is_db_configured() or not user_id:
        return
    try:
        with get_db_conn() as conn:
            if conn is None:
                return
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO public.profiles (id, name, email, year)
                    VALUES (%s::uuid, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE
                      SET name = COALESCE(NULLIF(EXCLUDED.name, ''), public.profiles.name),
                          year = EXCLUDED.year,
                          updated_at = NOW();
                    """,
                    (user_id, name, email, year),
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
