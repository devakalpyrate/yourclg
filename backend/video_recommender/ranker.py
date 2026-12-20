"""Phase 3: Stage A metadata ranker + Stage B ambiguity-gated transcript re-ranker."""
import math
import re
from datetime import datetime

from backend.video_recommender import budget, matcher, settings, transcript
from backend.video_recommender.keywords import CLICKBAIT_PATTERNS
from backend.video_recommender.trusted_channels import TRUSTED_CHANNELS


def channel_score(channel: str) -> float:
    return 1.0 if (channel or "").lower().strip() in TRUSTED_CHANNELS else 0.5


def quality_score(views: int, likes: int) -> float:
    view_part = min(1.0, math.log10(views + 1) / 6.0)
    like_part = min(1.0, (likes / max(views, 1)) / 0.04)
    return 0.7 * view_part + 0.3 * like_part


def duration_score(sec: int) -> float:
    if sec <= 0:
        return 0.5
    m = sec / 60.0
    if 8 <= m <= 40:
        return 1.0
    if m < 8:
        return max(0.2, m / 8.0)
    if m <= 90:
        return max(0.3, 1.0 - (m - 40) / 80.0)
    return 0.2


def yt_rank_score(position: int, n: int) -> float:
    return 1.0 - position / max(n, 1)


def penalties(v: dict, wanted_language) -> float:
    p = 0.0
    title = v.get("title", "")
    if (v.get("duration_sec", 0) and v["duration_sec"] <= 60) or "#shorts" in title.lower():
        p += settings.PENALTY_SHORTS
    letters = [c for c in title if c.isalpha()]
    caps = sum(1 for c in letters if c.isupper()) / len(letters) if letters else 0
    if (caps > 0.7 and len(letters) > 12) or any(
        re.search(x, title.lower()) for x in CLICKBAIT_PATTERNS
    ):
        p += settings.PENALTY_CLICKBAIT
    lang = (v.get("language") or "").lower()
    if wanted_language and lang and not lang.startswith(wanted_language.lower()):
        p += settings.PENALTY_LANGUAGE
    if settings.OUTDATED_BEFORE_YEAR and v.get("published"):
        try:
            if (
                datetime.fromisoformat(v["published"].replace("Z", "+00:00")).year
                < settings.OUTDATED_BEFORE_YEAR
            ):
                p += settings.PENALTY_OUTDATED
        except ValueError:
            pass
    return p


def _minmax(values: list) -> list:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return [0.5 if hi > 0 else 0.0 for _ in values]
    return [(x - lo) / (hi - lo) for x in values]


def _stage_b(videos: list, qi: dict):
    top = videos[: settings.TRANSCRIPT_TOP_K]
    if not top:
        return
    ambiguous = (
        top[0]["score"] < settings.CONFIDENT_SCORE
        or (top[0]["score"] - top[-1]["score"]) < settings.AMBIGUITY_GAP
    )
    query_text = f"{qi['topic']} {qi['original_query']}".strip()
    results = []
    for v in top:
        segs = budget.get_segments(v["id"], allow_fetch=ambiguous)
        if segs:
            results.append((v, transcript.match(query_text, segs)))
    if not results:
        return
    norm = _minmax([m["score"] for _, m in results])
    wb = settings.W_STAGE_B
    for (v, m), rt in zip(results, norm):
        if len(results) == 1:
            rt = min(1.0, m["score"] * 1.5)
        bonus = min(0.1, 0.03 * max(0, m["hits"] - 1))
        v["transcript_raw"] = m["score"]
        v["rel_transcript"] = min(1.0, rt + bonus)
        v["score"] = (
            wb["rel_transcript"] * v["rel_transcript"]
            + wb["rel"] * v["rel"]
            + wb["channel"] * v["channel_score"]
            + wb["quality"] * v["quality_score"]
            + wb["duration"] * v["duration_score"]
            - v["penalty"]
        )
        v["stage"] = "B"
        if m["start"] is not None:
            v["start"] = int(m["start"])


def _public(v: dict) -> dict:
    url = f"https://www.youtube.com/watch?v={v['id']}"
    if v.get("start"):
        url += f"&t={int(v['start'])}s"
    return {
        "id": v["id"],
        "title": v["title"],
        "channel": v["channel"],
        "thumbnail": v["thumbnail"],
        "url": url,
        "start_seconds": v.get("start"),
        "duration_sec": v["duration_sec"],
        "score": round(v["score"], 3),
        "stage": v["stage"],
    }


def rank(videos: list, qi: dict, use_transcripts: bool = True) -> list:
    if not videos:
        return []
    matcher.score_candidates(qi, videos)
    sem = _minmax([v["semantic_raw"] for v in videos])
    n = len(videos)
    wa = settings.W_STAGE_A
    for v, s in zip(videos, sem):
        v["rel"] = settings.KEYWORD_SHARE * v["keyword"] + (1 - settings.KEYWORD_SHARE) * s
        v["channel_score"] = channel_score(v["channel"])
        v["quality_score"] = quality_score(v["views"], v["likes"])
        v["duration_score"] = duration_score(v["duration_sec"])
        v["yt_rank_score"] = yt_rank_score(v["position"], n)
        v["penalty"] = penalties(v, qi.get("language"))
        v["score"] = (
            wa["rel"] * v["rel"]
            + wa["yt_rank"] * v["yt_rank_score"]
            + wa["channel"] * v["channel_score"]
            + wa["quality"] * v["quality_score"]
            + wa["duration"] * v["duration_score"]
            - v["penalty"]
        )
        v["stage"] = "A"
        v["start"] = (
            v["best_chapter"]["start"]
            if v["best_chapter"]
            and v["best_chapter"]["sim"] > 0
            and v["best_chapter"]["sim"] >= v["semantic_raw"] * 0.9
            else None
        )

    videos.sort(key=lambda v: v["score"], reverse=True)
    if use_transcripts:
        _stage_b(videos, qi)
        videos.sort(key=lambda v: v["score"], reverse=True)

    kept = [
        v
        for v in videos
        if v["score"] >= settings.MIN_SCORE
        and (
            v["keyword"] >= settings.MIN_KEYWORD
            or v["semantic_raw"] >= settings.MIN_ABS_SEMANTIC
            or v.get("transcript_raw", 0) >= settings.MIN_ABS_SEMANTIC
        )
    ][: settings.TOP_N]
    return [_public(v) for v in kept]
