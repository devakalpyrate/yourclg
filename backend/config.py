import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "").strip()
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
LOCAL_AUTH_SECRET = os.getenv("LOCAL_AUTH_SECRET", "btechx-dev-secret-key")
PORT = int(os.getenv("PORT", "8000"))

ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000,https://btechx.online",
    ).split(",")
    if origin.strip()
]


def is_supabase_configured() -> bool:
    return bool(
        SUPABASE_URL
        and SUPABASE_ANON_KEY
        and "your-project-id" not in SUPABASE_URL
        and "your-supabase-anon-key" not in SUPABASE_ANON_KEY
    )
