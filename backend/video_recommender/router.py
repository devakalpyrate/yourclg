"""Authenticated FastAPI router for BTechX Video Recommendations."""
from typing import List, Optional

from fastapi import APIRouter, Cookie, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import verify_access_token
from backend.rate_limit import is_rate_limited
from backend.video_recommender import pipeline, settings, store

router = APIRouter(prefix="/api/xchat/videos", tags=["xchat-videos"])


class HistoryTurn(BaseModel):
    role: str = Field(default="user", pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=1200)


class VideoRecommendRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=600)
    history: List[HistoryTurn] = Field(default_factory=list, max_length=10)
    preferred_language: Optional[str] = Field(default=None, max_length=10)


@router.get("/health")
def videos_health(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        return {"ok": True}
    return {
        "ok": True,
        "youtube_configured": bool(settings.YOUTUBE_API_KEY),
        "sheets_configured": store.is_sheets_configured(),
    }


@router.get("/recommended")
def recommended_sheet_videos(
    exclude: str = "",
    limit: int = 0,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    items, stats = store.list_sheet_videos_with_stats(limit=limit, exclude_id=exclude)
    return {"ok": True, "videos": items, "stats": stats}


@router.post("")
def recommend_videos(
    body: VideoRecommendRequest,
    request: Request,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")

    user_key = str(user.get("id") or user.get("email") or "user")
    limited, retry_after = is_rate_limited(
        request,
        action="xchat_videos",
        limit=15,
        window_s=60,
        subject=user_key,
    )
    if limited:
        raise HTTPException(
            status_code=429,
            detail="Too many video requests. Please wait a moment.",
            headers={"Retry-After": str(retry_after)},
        )

    from backend.xchat import _YT_CREDIT_LIMIT, _format_wait_time, consume_yt_credit

    allowed, yt_rem, yt_reset_in = consume_yt_credit(user_key)
    if not allowed:
        wait_txt = _format_wait_time(yt_reset_in)
        return {
            "ok": False,
            "status": "limit",
            "videos": [],
            "cached": False,
            "yt_remaining": 0,
            "yt_limit": _YT_CREDIT_LIMIT,
            "yt_reset_in": yt_reset_in,
            "detail": f"YouTube search limit reached (0/1). Come back after {wait_txt}.",
        }

    result = pipeline.run(
        query=body.query,
        history=[m.model_dump() for m in body.history],
        skip_clarify=True,
        preferred_language=body.preferred_language,
    )
    return {
        "ok": True,
        "status": result.get("status", "none"),
        "videos": result.get("videos", []),
        "cached": bool(result.get("cached", False)),
        "yt_remaining": yt_rem,
        "yt_limit": _YT_CREDIT_LIMIT,
        "yt_reset_in": yt_reset_in,
    }
