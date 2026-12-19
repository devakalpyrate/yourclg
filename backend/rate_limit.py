from collections import defaultdict
import time
from fastapi import HTTPException, Request

_RATE_BUCKETS: dict[str, list[float]] = defaultdict(list)
_MAX_BUCKETS = 5000


def get_client_ip(request: Request) -> str:
    """Extract client IP safely behind Vercel/reverse proxies without trusting client-spoofed first XFF hop."""
    vercel_ip = (request.headers.get("x-vercel-forwarded-for") or "").strip()
    if vercel_ip:
        return vercel_ip.split(",")[0].strip()[:64]
    x_real = (request.headers.get("x-real-ip") or "").strip()
    if x_real:
        return x_real[:64]
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        # Take the proxy-appended right-most entry rather than a client-forged leading value
        return xff.split(",")[-1].strip()[:64]
    return request.client.host if request.client else "unknown"


def _prune_if_needed(now: float, window_s: int) -> None:
    if len(_RATE_BUCKETS) <= _MAX_BUCKETS:
        return
    expired = [k for k, ts in _RATE_BUCKETS.items() if not ts or (now - ts[-1]) >= window_s]
    for k in expired:
        _RATE_BUCKETS.pop(k, None)
    if len(_RATE_BUCKETS) > _MAX_BUCKETS:
        for k in list(_RATE_BUCKETS.keys())[: len(_RATE_BUCKETS) - _MAX_BUCKETS]:
            _RATE_BUCKETS.pop(k, None)


def is_rate_limited(
    request: Request,
    action: str,
    limit: int = 60,
    window_s: int = 60,
    subject: str = "",
) -> tuple[bool, int]:
    """Sliding-window rate check. Returns (limited, retry_after_seconds)."""
    ip = get_client_ip(request)
    key = f"{action}:{ip}:{subject}" if subject else f"{action}:{ip}"
    now = time.time()
    recent = [t for t in _RATE_BUCKETS.get(key, ()) if now - t < window_s]
    if len(recent) >= limit:
        _RATE_BUCKETS[key] = recent
        retry_after = max(1, int(window_s - (now - recent[0])) + 1)
        return True, retry_after
    recent.append(now)
    _RATE_BUCKETS[key] = recent
    _prune_if_needed(now, window_s)
    return False, 0


def check_rate_limit(
    request: Request,
    action: str,
    limit: int = 10,
    window_s: int = 60,
    subject: str = "",
) -> None:
    """Enforce per-IP (and optional subject) rate limit, raising HTTP 429 on excess."""
    limited, retry_after = is_rate_limited(
        request,
        action=action,
        limit=limit,
        window_s=window_s,
        subject=subject,
    )
    if limited:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Please wait a minute and try again.",
            headers={"Retry-After": str(retry_after)},
        )
