"""Monthly transcript budget guard (cache first, never past budget - reserve)."""
from datetime import date
from backend.video_recommender import settings, store


def _key() -> str:
    return f"transcripts:{date.today().strftime('%Y-%m')}"


def used_this_month() -> int:
    return store.counter_get(_key())


def remaining() -> int:
    return max(0, settings.TRANSCRIPT_MONTHLY_BUDGET - settings.TRANSCRIPT_RESERVE - used_this_month())


def can_fetch(video_id: str) -> bool:
    if store.transcript_get(video_id) is not None:
        return False
    return remaining() > 0


def get_segments(video_id: str, allow_fetch: bool):
    from backend.video_recommender import transcript

    cached = store.transcript_get(video_id)
    if cached is not None:
        return cached
    if not (allow_fetch and can_fetch(video_id) and settings.TRANSCRIPT_API_URL):
        return None
    try:
        segments = transcript.fetch_remote(video_id)
    except Exception:
        return None
    store.counter_incr(_key())
    if segments:
        store.transcript_set(video_id, segments)
    return segments or None
