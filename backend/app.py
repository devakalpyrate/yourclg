import os
import re
from urllib.parse import quote
from fastapi import Cookie, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from backend.auth import _set_auth_cookie, router as auth_router, verify_access_token
from backend.config import ALLOWED_ORIGINS, BASE_DIR, is_supabase_configured
from backend.db import get_db_tables, is_db_configured
from backend.drive_sync import router as drive_sync_router
from backend.paper_engine import router as paper_router
from backend.rate_limit import is_rate_limited
from backend.xchat import router as xchat_router

_IS_PROD = bool(os.getenv("VERCEL"))
app = FastAPI(
    title="BTechX API",
    version="1.0.0",
    docs_url=None if _IS_PROD else "/docs",
    redoc_url=None if _IS_PROD else "/redoc",
    openapi_url=None if _IS_PROD else "/openapi.json",
)

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(paper_router)
app.include_router(xchat_router)
app.include_router(drive_sync_router)


@app.middleware("http")
async def security_and_cache_middleware(request: Request, call_next):
    raw_path = request.url.path.lower()
    segments = [s for s in raw_path.split("/") if s]
    if (
        any(s.startswith(".") for s in segments)
        or (segments and segments[0] in ("backend", "api") and not raw_path.startswith("/api/"))
        or raw_path.startswith("/client_secret")
        or raw_path in ("/main.py", "/requirements.txt", "/vercel.json", "/server.js", "/start-server.bat")
        or raw_path.endswith((".py", ".sql", ".bak", ".log", ".env"))
    ):
        return JSONResponse({"detail": "Access denied."}, status_code=403)

    if raw_path.startswith("/api/"):
        limit = 60 if raw_path == "/api/health" else 120
        action = "api_health" if raw_path == "/api/health" else "api_global"
        limited, retry_after = is_rate_limited(request, action=action, limit=limit, window_s=60)
        if limited:
            return JSONResponse(
                {"detail": "Too many requests. Please slow down and try again."},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if raw_path.startswith("/api/") or raw_path == "/version.json":
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["CDN-Cache-Control"] = "no-store"
        response.headers["Vercel-CDN-Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    elif raw_path.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".woff2")):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif raw_path.endswith((".js", ".css")) and "v=" in request.url.query:
        response.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    elif raw_path == "/" or raw_path.endswith((".html", ".js", ".css", ".json")):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.get("/api/health")
def health():
    tables = get_db_tables() if is_db_configured() else []
    return {
        "status": "ok",
        "db_connected": bool(tables),
    }


def _serve_protected_page(
    filename: str,
    btechx_token: str | None,
    btechx_session: str | None,
    btechx_refresh: str | None,
    query: str = "",
):
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        next_target = f"{filename}?{query}" if query else filename
        resp = RedirectResponse(
            url=f"/login.html?next={quote(next_target)}",
            status_code=302,
        )
        resp.headers["Cache-Control"] = "private, no-store, max-age=0"
        return resp
    resp = FileResponse(BASE_DIR / filename)
    resp.headers["Cache-Control"] = "private, no-store, max-age=0"
    _set_auth_cookie(resp, btechx_token or "", user)
    return resp


@app.get("/paper.html")
def protected_paper(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    return _serve_protected_page("paper.html", btechx_token, btechx_session, btechx_refresh)


@app.get("/articles.html")
def protected_articles(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    return _serve_protected_page("articles.html", btechx_token, btechx_session, btechx_refresh)


@app.get("/xchat.html")
def protected_xchat(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    return _serve_protected_page("xchat.html", btechx_token, btechx_session, btechx_refresh)


@app.get("/xchat.html/c{chat_id}")
def protected_xchat_thread(
    chat_id: str,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    if not re.fullmatch(r"[0-9][A-Za-z0-9]{15,39}", chat_id):
        raise HTTPException(status_code=404, detail="Not found")
    return _serve_protected_page("xchat.html", btechx_token, btechx_session, btechx_refresh)


@app.get("/video-viewer.html")
def protected_video_viewer(
    request: Request,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    return _serve_protected_page(
        "video-viewer.html",
        btechx_token,
        btechx_session,
        btechx_refresh,
        query=request.url.query,
    )


@app.get("/settings.html")
def protected_settings(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    return _serve_protected_page("profile.html", btechx_token, btechx_session, btechx_refresh)


@app.get("/profile.html")
def protected_profile(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    return _serve_protected_page("profile.html", btechx_token, btechx_session, btechx_refresh)


@app.get("/assets/js/articles-data.js")
def protected_articles_data(
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    resp = FileResponse(BASE_DIR / "assets" / "js" / "articles-data.js")
    resp.headers["Cache-Control"] = "private, no-store, max-age=0"
    return resp


@app.get("/doc")
def hidden_google_doc_redirect():
    resp = RedirectResponse(
        url="https://docs.google.com/document/d/1M5lLPt7skkmdENhcRH9hPJX8NWbkC0Vh/edit?usp=sharing&ouid=104923665099241157980&rtpof=true&sd=true",
        status_code=302,
    )
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/Data/Subjects/{file_path:path}")
@app.get("/Data/Syllabus/{file_path:path}")
def block_local_pdfs(file_path: str):
    raise HTTPException(
        status_code=404,
        detail="Local PDF serving is disabled. Use Google Drive links.",
    )


@app.get("/Data/Questions/{file_path:path}")
def protect_question_bank_files(
    file_path: str,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    lower = file_path.lower()
    if lower.endswith((".csv", ".xlsx", ".xls", ".json")):
        raise HTTPException(status_code=403, detail="Access denied.")
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    target = (BASE_DIR / "Data" / "Questions" / file_path).resolve()
    questions_root = (BASE_DIR / "Data" / "Questions").resolve()
    if questions_root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(target)


app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="frontend")
