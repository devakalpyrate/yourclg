"""Orchestrates Detection -> Intent -> Cache (Memory / Google Sheet / PG) -> YouTube -> Rank."""
import logging

from backend.video_recommender import (
    detector,
    intent,
    query_builder,
    ranker,
    settings,
    store,
    youtube_client,
)
from backend.video_recommender.normalize import normalize

logger = logging.getLogger("btechx.video.pipeline")


def run(
    query: str,
    history=None,
    intent_answer=None,
    skip_clarify: bool = True,
    preferred_language=None,
) -> dict:
    det = detector.detect(query)
    if not det["need_video"]:
        return {"status": "none", "videos": [], "cached": False}

    ctx = intent.resolve_intent(
        query,
        history,
        intent_answer=intent_answer,
        skip_clarify=skip_clarify,
        preferred_language=preferred_language,
    )
    if ctx.get("needs_clarification"):
        return {
            "status": "clarify",
            "videos": [],
            "clarify": {"question": ctx["question"], "options": ctx["options"]},
        }
    if not ctx["topic"]:
        return {"status": "none", "videos": [], "cached": False}

    cache_key = f"videos:{ctx['topic']}:{ctx['intent']}:{ctx['language'] or 'any'}"
    cached = store.cache_get(cache_key)
    if cached is not None:
        return {"status": "ok" if cached else "none", "videos": cached, "cached": True}

    # Fuzzy-search existing Google Sheet rows BEFORE spending YouTube API quota
    sheet_matches = store.search_sheet_videos(f"{ctx['topic']} {query}", limit=settings.TOP_N)
    if len(sheet_matches) >= settings.TOP_N:
        return {"status": "ok", "videos": sheet_matches, "cached": True}

    queries = query_builder.build_queries(ctx)
    seen, videos = set(), []
    for q in queries:
        try:
            for v in youtube_client.search(q, language=ctx["language"]):
                if v["id"] not in seen:
                    seen.add(v["id"])
                    v["position"] = len(videos)
                    videos.append(v)
        except Exception as exc:
            logger.warning("YouTube search failed for '%s': %s", q, exc)
            continue

    qi = {
        "topic": ctx["topic"],
        "original_query": normalize(query),
        "language": ctx["language"],
    }
    ranked = ranker.rank(videos, qi, use_transcripts=True)
    if videos:
        store.cache_set(cache_key, ranked, settings.RESULT_CACHE_TTL_SEC, ctx=ctx)

    return {
        "status": "ok" if ranked else "none",
        "videos": ranked,
        "cached": False,
    }
