"""Video Recommender storage layer:
1. 5-minute in-memory hot cache (instant repeated hits on Vercel / local)
2. Private Google Sheet store via RS256 Service Account JWT (if YOUTUBE_SHEET_ID + creds set)
3. Automatic Supabase Postgres fallback (video_cache, video_transcripts, video_counters)
"""
import base64
import json
import logging
import time
import urllib.parse
import urllib.request
from typing import Optional

from backend.core.database import get_db_conn, is_db_configured
from backend.video_recommender import settings

logger = logging.getLogger("btechx.video.store")

_MEM_CACHE: dict[str, tuple[float, list]] = {}
_MEM_COUNTERS: dict[str, int] = {}
_SHEET_TOKEN_CACHE: dict[str, object] = {"token": "", "exp": 0.0}
_PG_READY = False
_SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
_SHEET_HEADERS = [
    "cache_key", "topic", "intent", "language", "video_id",
    "title", "channel", "thumbnail", "duration_sec", "start_seconds",
    "url", "score", "stage", "approved", "updated_at", "expires_at",
]


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sanitize_sheet_cell(value: object) -> str:
    s = str(value or "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _load_service_account() -> Optional[dict]:
    if settings.GOOGLE_SERVICE_ACCOUNT_JSON:
        try:
            return json.loads(settings.GOOGLE_SERVICE_ACCOUNT_JSON)
        except Exception as exc:
            logger.warning("Invalid GOOGLE_SERVICE_ACCOUNT_JSON: %s", exc)
            return None
    if settings.GOOGLE_SERVICE_ACCOUNT_FILE:
        try:
            with open(settings.GOOGLE_SERVICE_ACCOUNT_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception as exc:
            logger.warning("Could not read GOOGLE_SERVICE_ACCOUNT_FILE: %s", exc)
            return None
    return None


def is_sheets_configured() -> bool:
    return bool(settings.YOUTUBE_SHEET_ID and (settings.GOOGLE_SERVICE_ACCOUNT_JSON or settings.GOOGLE_SERVICE_ACCOUNT_FILE))


def _get_sheets_access_token() -> Optional[str]:
    now = time.time()
    if _SHEET_TOKEN_CACHE["token"] and now < float(_SHEET_TOKEN_CACHE["exp"]) - 60:
        return str(_SHEET_TOKEN_CACHE["token"])
    sa = _load_service_account()
    if not sa or not sa.get("client_email") or not sa.get("private_key"):
        return None
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        iat = int(now)
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
        claims = _b64url(
            json.dumps(
                {
                    "iss": sa["client_email"],
                    "scope": _SHEETS_SCOPE,
                    "aud": "https://oauth2.googleapis.com/token",
                    "iat": iat,
                    "exp": iat + 3600,
                }
            ).encode("utf-8")
        )
        signing_input = f"{header}.{claims}".encode("ascii")
        private_key = serialization.load_pem_private_key(sa["private_key"].encode("utf-8"), password=None)
        signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        assertion = f"{header}.{claims}.{_b64url(signature)}"

        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=urllib.parse.urlencode(
                {
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=6) as r:
            tok_data = json.loads(r.read().decode("utf-8"))
        access_tok = str(tok_data.get("access_token") or "")
        if access_tok:
            _SHEET_TOKEN_CACHE["token"] = access_tok
            _SHEET_TOKEN_CACHE["exp"] = now + int(tok_data.get("expires_in") or 3500)
            return access_tok
    except Exception as exc:
        logger.warning("Google Sheets JWT auth failed: %s", exc)
    return None


def _sheets_request(method: str, path: str, body: Optional[dict] = None) -> Optional[dict]:
    tok = _get_sheets_access_token()
    if not tok:
        return None
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{settings.YOUTUBE_SHEET_ID}/{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {tok}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=6) as r:
        raw = r.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def _sheet_get_videos(cache_key: str) -> Optional[list]:
    if not is_sheets_configured():
        return None
    try:
        res = _sheets_request("GET", "values/videos!A2:P2000")
        rows = (res or {}).get("values") or []
        now = time.time()
        matches = []
        for row in rows:
            if not row or row[0] != cache_key:
                continue
            approved = str(row[13] if len(row) > 13 else "TRUE").strip().upper()
            if approved in ("FALSE", "0", "NO"):
                continue
            expires_at = float(row[15]) if len(row) > 15 and str(row[15]).strip() else 0.0
            if expires_at and now > expires_at:
                continue
            matches.append(
                {
                    "id": row[4] if len(row) > 4 else "",
                    "title": row[5] if len(row) > 5 else "",
                    "channel": row[6] if len(row) > 6 else "",
                    "thumbnail": row[7] if len(row) > 7 else "",
                    "duration_sec": int(float(row[8] or 0)) if len(row) > 8 else 0,
                    "start_seconds": int(float(row[9])) if len(row) > 9 and str(row[9]).strip() else None,
                    "url": row[10] if len(row) > 10 else "",
                    "score": float(row[11] or 0) if len(row) > 11 else 0.0,
                    "stage": row[12] if len(row) > 12 else "A",
                }
            )
        return matches if matches else None
    except Exception as exc:
        logger.warning("Google Sheet read failed: %s", exc)
        return None


def list_sheet_videos_with_stats(limit: int = 0, exclude_id: str = "") -> tuple[list, dict]:
    """Return unique approved, non-expired videos cached in the private Google Sheet plus row audit stats."""
    raw_lim = int(limit or 0)
    safe_limit = 0 if raw_lim <= 0 else max(1, min(1000, raw_lim))
    excl = str(exclude_id or "").strip()
    now = time.time()
    all_key = "__sheet_all_videos__"
    stats_key = "__sheet_all_videos_stats__"
    cached_all = _MEM_CACHE.get(all_key)
    cached_stats = _MEM_CACHE.get(stats_key)
    items: list = []
    stats: dict = {
        "sheet_total_rows": 0,
        "unique_valid": 0,
        "returned_count": 0,
        "skipped_duplicates": 0,
        "skipped_unapproved": 0,
        "skipped_expired": 0,
        "skipped_invalid": 0,
    }

    if cached_all and now < cached_all[0] and cached_stats and now < cached_stats[0]:
        items = list(cached_all[1])
        stats = dict(cached_stats[1])
    elif is_sheets_configured():
        try:
            res = _sheets_request("GET", "values/videos!A2:P")
            rows = (res or {}).get("values") or []
            seen = set()
            stats["sheet_total_rows"] = len(rows)
            # Walk newest-first so latest recommendations appear on top
            for row in reversed(rows):
                if not row or len(row) < 6:
                    stats["skipped_invalid"] += 1
                    continue
                vid = str(row[4] or "").strip()
                if not vid:
                    stats["skipped_invalid"] += 1
                    continue
                if vid in seen:
                    stats["skipped_duplicates"] += 1
                    continue
                approved = str(row[13] if len(row) > 13 else "TRUE").strip().upper()
                if approved in ("FALSE", "0", "NO"):
                    stats["skipped_unapproved"] += 1
                    continue
                expires_at = 0.0
                if len(row) > 15 and str(row[15]).strip():
                    try:
                        expires_at = float(row[15])
                    except Exception:
                        expires_at = 0.0
                if expires_at and now > expires_at:
                    stats["skipped_expired"] += 1
                    continue
                seen.add(vid)
                items.append({
                    "id": vid,
                    "title": str(row[5] or "YouTube Video")[:140],
                    "channel": str(row[6] if len(row) > 6 else "YouTube")[:80],
                    "thumbnail": str(row[7] if len(row) > 7 else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
                    "duration_sec": int(float(row[8] or 0)) if len(row) > 8 and str(row[8]).strip() else 0,
                    "start_seconds": int(float(row[9])) if len(row) > 9 and str(row[9]).strip() else None,
                    "url": str(row[10] if len(row) > 10 else f"https://www.youtube.com/watch?v={vid}"),
                })
            stats["unique_valid"] = len(items)
            _MEM_CACHE[all_key] = (now + settings.MEMORY_CACHE_TTL_SEC, items)
            _MEM_CACHE[stats_key] = (now + settings.MEMORY_CACHE_TTL_SEC, stats)
        except Exception as exc:
            logger.warning("Google Sheet list_sheet_videos failed: %s", exc)

    if excl:
        items = [v for v in items if v.get("id") != excl]
    out_items = items if safe_limit == 0 else items[:safe_limit]
    stats["returned_count"] = len(out_items)
    return out_items, stats


def list_sheet_videos(limit: int = 12, exclude_id: str = "") -> list:
    """Return unique approved, non-expired videos cached in the private Google Sheet."""
    items, _ = list_sheet_videos_with_stats(limit=limit, exclude_id=exclude_id)
    return items


def search_sheet_videos(query: str, limit: int = 3) -> list:
    """Fuzzy token-match a query against all cached Google Sheet videos BEFORE calling YouTube API."""
    from backend.video_recommender.normalize import content_tokens

    q_tokens = set(content_tokens(query))
    if not q_tokens:
        return []
    safe_limit = max(1, min(6, int(limit or 3)))
    all_vids = list_sheet_videos(limit=300)
    if not all_vids:
        return []

    scored = []
    for v in all_vids:
        dur = int(v.get("duration_sec") or 0)
        if dur and dur < settings.MIN_VIDEO_DURATION_SEC:
            continue
        haystack = f"{v.get('title', '')} {v.get('channel', '')}"
        v_tokens = set(content_tokens(haystack))
        overlap = len(q_tokens & v_tokens)
        if overlap == 0:
            continue
        # Score by token coverage (require at least 50% of meaningful tokens or 2 matches)
        ratio = overlap / len(q_tokens)
        if ratio >= 0.5 or overlap >= 2:
            scored.append((overlap, ratio, v))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [v for _, _, v in scored[:safe_limit]]


def _sheet_append_videos(cache_key: str, videos: list, ctx: dict, ttl_sec: int) -> bool:
    if not is_sheets_configured() or not videos:
        return False
    try:
        # Ensure header exists if sheet is empty
        head = _sheets_request("GET", "values/videos!A1:P1") or {}
        if not head.get("values"):
            _sheets_request(
                "PUT",
                "values/videos!A1:P1?valueInputOption=RAW",
                {"values": [_SHEET_HEADERS]},
            )
        now = int(time.time())
        exp = now + int(ttl_sec)
        values = [
            [
                _sanitize_sheet_cell(cache_key),
                _sanitize_sheet_cell(ctx.get("topic")),
                _sanitize_sheet_cell(ctx.get("intent")),
                _sanitize_sheet_cell(ctx.get("language") or "any"),
                _sanitize_sheet_cell(v.get("id")),
                _sanitize_sheet_cell(v.get("title")),
                _sanitize_sheet_cell(v.get("channel")),
                _sanitize_sheet_cell(v.get("thumbnail")),
                int(v.get("duration_sec") or 0),
                "" if v.get("start_seconds") is None else int(v["start_seconds"]),
                _sanitize_sheet_cell(v.get("url")),
                float(v.get("score") or 0),
                _sanitize_sheet_cell(v.get("stage") or "A"),
                "TRUE",
                now,
                exp,
            ]
            for v in videos
        ]
        _sheets_request(
            "POST",
            "values/videos!A:P:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS",
            {"values": values},
        )
        return True
    except Exception as exc:
        logger.warning("Google Sheet append failed: %s", exc)
        return False


def _ensure_pg_tables(cur) -> None:
    global _PG_READY
    if _PG_READY:
        return
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS public.video_cache (
            cache_key TEXT PRIMARY KEY,
            data_json TEXT NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL
        );
        CREATE TABLE IF NOT EXISTS public.video_transcripts (
            video_id TEXT PRIMARY KEY,
            data_json TEXT NOT NULL,
            saved_at DOUBLE PRECISION NOT NULL
        );
        CREATE TABLE IF NOT EXISTS public.video_counters (
            counter_key TEXT PRIMARY KEY,
            counter_val INTEGER NOT NULL DEFAULT 0
        );
        ALTER TABLE public.video_cache ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.video_transcripts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.video_counters ENABLE ROW LEVEL SECURITY;
        """
    )
    _PG_READY = True


def cache_get(key: str) -> Optional[list]:
    now = time.time()
    mem = _MEM_CACHE.get(key)
    if mem and now < mem[0]:
        return mem[1]

    if is_sheets_configured():
        sheet_hit = _sheet_get_videos(key)
        if sheet_hit is not None:
            _MEM_CACHE[key] = (now + settings.MEMORY_CACHE_TTL_SEC, sheet_hit)
            return sheet_hit

    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        _ensure_pg_tables(cur)
                        cur.execute(
                            "SELECT data_json, expires_at FROM public.video_cache WHERE cache_key = %s;",
                            (key,),
                        )
                        row = cur.fetchone()
                        if row and float(row[1]) > now:
                            parsed = json.loads(row[0])
                            _MEM_CACHE[key] = (now + settings.MEMORY_CACHE_TTL_SEC, parsed)
                            return parsed
        except Exception as exc:
            logger.warning("video_cache PG get failed: %s", exc)
    return None


def cache_set(key: str, videos: list, ttl_sec: int, ctx: Optional[dict] = None) -> None:
    now = time.time()
    if len(_MEM_CACHE) > 300:
        _MEM_CACHE.clear()
    _MEM_CACHE[key] = (now + settings.MEMORY_CACHE_TTL_SEC, videos)

    if is_sheets_configured():
        _sheet_append_videos(key, videos, ctx or {}, ttl_sec)

    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        _ensure_pg_tables(cur)
                        cur.execute(
                            """
                            INSERT INTO public.video_cache (cache_key, data_json, expires_at)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (cache_key) DO UPDATE
                              SET data_json = EXCLUDED.data_json,
                                  expires_at = EXCLUDED.expires_at;
                            """,
                            (key, json.dumps(videos), now + ttl_sec),
                        )
        except Exception as exc:
            logger.warning("video_cache PG set failed: %s", exc)


def transcript_get(video_id: str) -> Optional[list]:
    if not is_db_configured():
        return None
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_pg_tables(cur)
                    cur.execute(
                        "SELECT data_json FROM public.video_transcripts WHERE video_id = %s;",
                        (video_id,),
                    )
                    row = cur.fetchone()
                    return json.loads(row[0]) if row else None
    except Exception as exc:
        logger.warning("video_transcripts get failed: %s", exc)
    return None


def transcript_set(video_id: str, segments: list) -> None:
    if not is_db_configured():
        return
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_pg_tables(cur)
                    cur.execute(
                        """
                        INSERT INTO public.video_transcripts (video_id, data_json, saved_at)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (video_id) DO UPDATE
                          SET data_json = EXCLUDED.data_json,
                              saved_at = EXCLUDED.saved_at;
                        """,
                        (video_id, json.dumps(segments), time.time()),
                    )
    except Exception as exc:
        logger.warning("video_transcripts set failed: %s", exc)


def counter_get(key: str) -> int:
    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        _ensure_pg_tables(cur)
                        cur.execute(
                            "SELECT counter_val FROM public.video_counters WHERE counter_key = %s;",
                            (key,),
                        )
                        row = cur.fetchone()
                        val = int(row[0]) if row else 0
                        _MEM_COUNTERS[key] = max(val, _MEM_COUNTERS.get(key, 0))
                        return _MEM_COUNTERS[key]
        except Exception as exc:
            logger.warning("video_counters get failed: %s", exc)
    return _MEM_COUNTERS.get(key, 0)


def counter_incr(key: str, by: int = 1) -> int:
    if len(_MEM_COUNTERS) > 100:
        _MEM_COUNTERS.clear()
    _MEM_COUNTERS[key] = _MEM_COUNTERS.get(key, 0) + by
    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        _ensure_pg_tables(cur)
                        cur.execute(
                            """
                            INSERT INTO public.video_counters (counter_key, counter_val)
                            VALUES (%s, %s)
                            ON CONFLICT (counter_key) DO UPDATE
                              SET counter_val = public.video_counters.counter_val + EXCLUDED.counter_val
                            RETURNING counter_val;
                            """,
                            (key, by),
                        )
                        row = cur.fetchone()
                        val = int(row[0]) if row else _MEM_COUNTERS[key]
                        _MEM_COUNTERS[key] = max(val, _MEM_COUNTERS[key])
                        return _MEM_COUNTERS[key]
        except Exception as exc:
            logger.warning("video_counters incr failed: %s", exc)
    return _MEM_COUNTERS[key]
