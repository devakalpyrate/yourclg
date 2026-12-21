"""Tunable settings and environment configuration for the BTechX Video Recommender."""
import os
from backend.config import (
    BASE_DIR,
    NVIDIA_API_KEY,
    NVIDIA_EMBED_MODEL,
    NVIDIA_MODEL,
)

# ---- YouTube & Google Sheets (private backend-only) ----
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "").strip()
YOUTUBE_SHEET_ID = os.getenv("YOUTUBE_SHEET_ID", "").strip()
GOOGLE_SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()

# ---- Optional Transcript Service ----
TRANSCRIPT_API_URL = os.getenv("TRANSCRIPT_API_URL", "").strip()
TRANSCRIPT_API_KEY = os.getenv("TRANSCRIPT_API_KEY", "").strip()
TRANSCRIPT_API_KEY_HEADER = os.getenv("TRANSCRIPT_API_KEY_HEADER", "x-api-key").strip()
TRANSCRIPT_VIDEO_PARAM = os.getenv("TRANSCRIPT_VIDEO_PARAM", "video_id").strip()

# ---- NVIDIA LLM (used ONLY to write 1-2 YouTube search queries) ----
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
QUERY_MODELS = [
    NVIDIA_MODEL or "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "google/gemma-3-12b-it",
]
EMBEDDING_MODEL = os.getenv("NVIDIA_EMBEDDING_MODEL", NVIDIA_EMBED_MODEL or "").strip()
LLM_TIMEOUT_SEC = 5
EMBED_TIMEOUT_SEC = 5
YT_TIMEOUT_SEC = 6
TRANSCRIPT_TIMEOUT_SEC = 6

# ---- Paths ----
TOPICS_PATH = str(BASE_DIR / "Data" / "syllabus_topics.json")

# ---- Detection ----
DETECT_THRESHOLD = 0.5
TOPIC_MATCH_RATIO = 0.6

# ---- Intent ----
HISTORY_MESSAGES = 5
CLARIFY_ENABLED = False  # Keep XChat non-blocking; use defaults when intent is broad
DEFAULT_INTENT = "concept"
DEFAULT_LEVEL = "beginner"
DEFAULT_LANGUAGE = "hi"  # Prefer Hindi / Indian educational videos by default
DEFAULT_REGION_CODE = "IN"

# ---- YouTube Quota ----
YT_MAX_RESULTS = 10
YT_DAILY_SEARCH_CAP = 90
MAX_QUERIES = 2
MIN_VIDEO_DURATION_SEC = 120  # Exclude Shorts & <2 min clips; keep full lectures/videos

# ---- Ranking Weights & Floors ----
W_STAGE_A = {"rel": 0.50, "yt_rank": 0.15, "channel": 0.15, "quality": 0.10, "duration": 0.10}
W_STAGE_B = {"rel_transcript": 0.55, "rel": 0.15, "channel": 0.10, "quality": 0.10, "duration": 0.10}
KEYWORD_SHARE = 0.5
MIN_KEYWORD = 0.25
MIN_ABS_SEMANTIC = 0.35
MIN_SCORE = 0.45
TOP_N = 3

PENALTY_SHORTS = 0.30
PENALTY_CLICKBAIT = 0.30
PENALTY_LANGUAGE = 0.20
PENALTY_OUTDATED = 0.50
OUTDATED_BEFORE_YEAR = None

# ---- Transcripts (Stage B) ----
TRANSCRIPT_MONTHLY_BUDGET = 100
TRANSCRIPT_RESERVE = 10
TRANSCRIPT_TOP_K = 3
AMBIGUITY_GAP = 0.12
CONFIDENT_SCORE = 0.60
CHUNK_WORDS = 170

# ---- Cache TTLs ----
RESULT_CACHE_TTL_SEC = 30 * 24 * 3600  # 30 days in Google Sheet / Postgres
MEMORY_CACHE_TTL_SEC = 300             # 5 minutes in-memory hot cache
