from typing import Optional
from supabase import Client, create_client
from backend.config import SUPABASE_ANON_KEY, SUPABASE_URL, is_supabase_configured

_client: Optional[Client] = None


def get_supabase_client() -> Optional[Client]:
    global _client
    if not is_supabase_configured():
        return None
    if _client is None:
        _client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)
    return _client
