"""Unicode-safe query normalization and tokenization (supports Hindi/Odia/etc.)."""
import re
from backend.video_recommender.keywords import SCRIPT_RANGES, STOPWORDS, SYNONYMS

_TOKEN_RE = re.compile(r"c\+\+|c#|[^\s\.,;:!?\"'()\[\]{}<>/\\|@#$%^&*+=~`_\-]+", re.UNICODE)
_KEEP_SHORT = {"c"}


def normalize(text: str) -> str:
    q = (text or "").lower().strip()
    q = re.sub(r"\s+", " ", q)
    for phrase in sorted(SYNONYMS, key=len, reverse=True):
        q = re.sub(rf"(?<!\w){re.escape(phrase)}(?!\w)", SYNONYMS[phrase], q)
    return q


def tokens(text: str) -> list:
    return _TOKEN_RE.findall((text or "").lower())


def content_tokens(text: str) -> list:
    return [t for t in tokens(text) if t not in STOPWORDS and (len(t) > 1 or t in _KEEP_SHORT)]


def detect_script_language(text: str):
    counts = {}
    for ch in text or "":
        cp = ord(ch)
        for lo, hi, code in SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[code] = counts.get(code, 0) + 1
                break
    return max(counts, key=counts.get) if counts else None
