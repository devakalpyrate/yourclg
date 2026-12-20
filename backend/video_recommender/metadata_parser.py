"""Parse chapter timestamps and clean URLs/noise from YouTube descriptions."""
import re

_CHAPTER_RE = re.compile(r"^\s*[\[\(]?(\d{1,2}(?::\d{2}){1,2})[\]\)]?\s*[-–—:.)]?\s*(.+?)\s*$")


def to_seconds(ts: str) -> int:
    parts = [int(p) for p in ts.split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def parse_chapters(description: str) -> list:
    chapters = []
    for line in (description or "").splitlines():
        m = _CHAPTER_RE.match(line)
        if m and len(m.group(2)) > 2:
            chapters.append((to_seconds(m.group(1)), m.group(2)))
    return chapters if len(chapters) >= 2 else []


def clean_description(description: str, limit: int = 600) -> str:
    text = re.sub(r"https?://\S+", " ", description or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]
