"""Stage B: transcript chunk matching (optional remote transcript API)."""
import json
import urllib.parse
import urllib.request

from backend.video_recommender import embeddings, settings


def _parse_segments(payload) -> list:
    if isinstance(payload, dict):
        for key in ("transcript", "segments", "data", "content", "captions"):
            if key in payload:
                return _parse_segments(payload[key])
        return []
    if isinstance(payload, str):
        return [{"start": None, "text": payload}] if payload.strip() else []
    segs = []
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, str):
                segs.append({"start": None, "text": item})
            elif isinstance(item, dict):
                text = item.get("text") or item.get("snippet") or ""
                start = item.get("start", item.get("offset", item.get("startTime")))
                try:
                    start = float(start) if start is not None else None
                    if start is not None and start > 100000:
                        start /= 1000.0
                except (TypeError, ValueError):
                    start = None
                if text.strip():
                    segs.append({"start": start, "text": text.strip()})
    return segs


def fetch_remote(video_id: str) -> list:
    if not settings.TRANSCRIPT_API_URL:
        raise RuntimeError("TRANSCRIPT_API_URL not set")
    url = f"{settings.TRANSCRIPT_API_URL}?{urllib.parse.urlencode({settings.TRANSCRIPT_VIDEO_PARAM: video_id})}"
    headers = {}
    if settings.TRANSCRIPT_API_KEY:
        headers[settings.TRANSCRIPT_API_KEY_HEADER] = settings.TRANSCRIPT_API_KEY
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=settings.TRANSCRIPT_TIMEOUT_SEC) as r:
        return _parse_segments(json.loads(r.read().decode("utf-8")))


def chunk(segments: list) -> list:
    chunks, words, start = [], [], None
    for seg in segments:
        if not words:
            start = seg["start"]
        words += seg["text"].split()
        if len(words) >= settings.CHUNK_WORDS:
            chunks.append({"start": start, "text": " ".join(words)})
            words = []
    if words:
        chunks.append({"start": start, "text": " ".join(words)})
    return chunks


def match(query_text: str, segments: list) -> dict:
    chunks = chunk(segments)
    if not chunks:
        return {"score": 0.0, "hits": 0, "start": None}
    sims = embeddings.similarity(query_text, [c["text"] for c in chunks])
    best_i = max(range(len(sims)), key=lambda i: sims[i])
    top = sims[best_i]
    hits = sum(1 for s in sims if top > 0 and s >= 0.8 * top)
    return {"score": top, "hits": hits, "start": chunks[best_i]["start"]}
