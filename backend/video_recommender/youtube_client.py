"""YouTube Data API v3 client with daily quota protection."""
import json
import re
import urllib.parse
import urllib.request
from datetime import date

from backend.video_recommender import settings, store

_API = "https://www.googleapis.com/youtube/v3"


def parse_duration(iso: str) -> int:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def search(query: str, language=None, max_results=None) -> list:
    if not settings.YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY not set")
    key = f"yt_search:{date.today().isoformat()}"
    if store.counter_get(key) >= settings.YT_DAILY_SEARCH_CAP:
        raise RuntimeError("daily YouTube search cap reached")

    params = {
        "part": "snippet",
        "type": "video",
        "q": query,
        "key": settings.YOUTUBE_API_KEY,
        "maxResults": max_results or settings.YT_MAX_RESULTS,
        "videoEmbeddable": "true",
        "regionCode": settings.DEFAULT_REGION_CODE,
        "relevanceLanguage": language or settings.DEFAULT_LANGUAGE,
    }
    search_url = f"{_API}/search?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(search_url, timeout=settings.YT_TIMEOUT_SEC) as r:
        data = json.loads(r.read().decode("utf-8"))
    store.counter_incr(key)
    ids = [
        it["id"]["videoId"]
        for it in data.get("items", [])
        if isinstance(it.get("id"), dict) and it["id"].get("videoId")
    ]
    if not ids:
        return []

    det_params = {
        "part": "snippet,contentDetails,statistics",
        "id": ",".join(ids),
        "key": settings.YOUTUBE_API_KEY,
    }
    det_url = f"{_API}/videos?{urllib.parse.urlencode(det_params)}"
    with urllib.request.urlopen(det_url, timeout=settings.YT_TIMEOUT_SEC) as r:
        det_data = json.loads(r.read().decode("utf-8"))
    by_id = {v["id"]: v for v in det_data.get("items", [])}

    out = []
    for pos, vid in enumerate(ids):
        v = by_id.get(vid)
        if not v:
            continue
        sn, st = v["snippet"], v.get("statistics", {})
        dur_sec = parse_duration(v.get("contentDetails", {}).get("duration", ""))
        if dur_sec and dur_sec < settings.MIN_VIDEO_DURATION_SEC:
            continue
        out.append(
            {
                "id": vid,
                "position": pos,
                "title": sn.get("title", ""),
                "description": sn.get("description", ""),
                "tags": sn.get("tags", []),
                "channel": sn.get("channelTitle", ""),
                "thumbnail": sn.get("thumbnails", {}).get("medium", {}).get("url", ""),
                "duration_sec": dur_sec,
                "views": int(st.get("viewCount", 0) or 0),
                "likes": int(st.get("likeCount", 0) or 0),
                "language": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage"),
                "published": sn.get("publishedAt", ""),
            }
        )
    return out
