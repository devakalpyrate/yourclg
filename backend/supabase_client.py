from typing import Any, Optional
from backend.config import SUPABASE_ANON_KEY, SUPABASE_URL, is_supabase_configured

_client: Optional[Any] = None


def get_supabase_client() -> Optional[Any]:
    global _client
    if not is_supabase_configured():
        return None
    if _client is None:
        from supabase import create_client

        _client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)
    return _client
