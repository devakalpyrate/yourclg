import hashlib
import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "").strip()
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
GMAIL_USER = os.getenv("GMAIL_USER", "").strip()
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
EMAIL_PROVIDER = os.getenv("EMAIL_PROVIDER", "").strip().lower()
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY", "").strip()
FROM_EMAIL = os.getenv("FROM_EMAIL", "noreply@btechx.online").strip()
FROM_NAME = os.getenv("FROM_NAME", "BTechX").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY", "").strip()
NVIDIA_MODEL = os.getenv("NVIDIA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b").strip()
NVIDIA_EMBED_MODEL = os.getenv("NVIDIA_EMBED_MODEL", "nvidia/nemotron-3.5-embed-1b").strip()
PINECONE_API_KEY = os.getenv("PINECONE_API_KEY", "").strip()
PINECONE_INDEX = os.getenv("PINECONE_INDEX", "btechx-notes").strip()
PINECONE_HOST = os.getenv("PINECONE_HOST", "").strip()
DATA_ENCRYPTION_KEY = os.getenv("DATA_ENCRYPTION_KEY", "").strip()
RESEARCH_PAPERS_DRIVE_FOLDER_ID = os.getenv("RESEARCH_PAPERS_DRIVE_FOLDER_ID", "").strip()
OWNER_DRIVE_REFRESH_TOKEN = os.getenv("OWNER_DRIVE_REFRESH_TOKEN", "").strip()

_raw_secret = os.getenv("LOCAL_AUTH_SECRET", "").strip()
if _raw_secret and _raw_secret != "btechx-dev-secret-key":
    LOCAL_AUTH_SECRET = _raw_secret
elif SUPABASE_SERVICE_ROLE_KEY:
    LOCAL_AUTH_SECRET = hashlib.sha256(
        f"btechx:{SUPABASE_SERVICE_ROLE_KEY}:{SUPABASE_ANON_KEY}".encode("utf-8")
    ).hexdigest()
elif DATA_ENCRYPTION_KEY:
    LOCAL_AUTH_SECRET = hashlib.sha256(
        f"btechx:auth:{DATA_ENCRYPTION_KEY}".encode("utf-8")
    ).hexdigest()
elif os.getenv("VERCEL"):
    raise RuntimeError("LOCAL_AUTH_SECRET (or SUPABASE_SERVICE_ROLE_KEY / DATA_ENCRYPTION_KEY) must be set in production.")
else:
    LOCAL_AUTH_SECRET = secrets.token_hex(32)

_raw_otp_secret = os.getenv("OTP_SECRET", "").strip()
OTP_SECRET = (
    _raw_otp_secret
    if _raw_otp_secret
    else hashlib.sha256(f"btechx:otp:{LOCAL_AUTH_SECRET}".encode("utf-8")).hexdigest()
)
ALLOW_DEV_OTP = (
    os.getenv("ALLOW_DEV_OTP", "").strip().lower() in ("1", "true", "yes")
    and not os.getenv("VERCEL")
)
PORT = int(os.getenv("PORT", "8000"))

ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000,https://btechx.online",
    ).split(",")
    if origin.strip()
]

for _vercel_host in (
    os.getenv("VERCEL_URL", "").strip(),
    os.getenv("VERCEL_BRANCH_URL", "").strip(),
    os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip(),
):
    if _vercel_host:
        _origin = _vercel_host if _vercel_host.startswith("http") else f"https://{_vercel_host}"
        if _origin not in ALLOWED_ORIGINS:
            ALLOWED_ORIGINS.append(_origin)


def is_supabase_configured() -> bool:
    return bool(
        SUPABASE_URL
        and SUPABASE_ANON_KEY
        and "your-project-id" not in SUPABASE_URL
        and "your-supabase-anon-key" not in SUPABASE_ANON_KEY
    )
