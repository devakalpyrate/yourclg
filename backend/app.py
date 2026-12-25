import html
import json
import os
import re
import uuid
from urllib.parse import quote
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi import Cookie, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from backend.auth import _set_auth_cookie, router as auth_router, verify_access_token
from backend.config import ALLOWED_ORIGINS, BASE_DIR, is_supabase_configured
from backend.db import check_user_exists, get_db_tables, get_profile_auth_info, get_user_preferences, is_db_configured
from backend.drive_sync import router as drive_sync_router
from backend.paper_engine import router as paper_router
from backend.papers import (
    _list_published_papers,
    build_dynamic_sitemap_xml,
    get_published_paper_by_id,
    render_research_paper_detail_html,
    render_research_papers_directory_html,
    router as papers_router,
)
from backend.rate_limit import check_rate_limit, is_rate_limited
from backend.video_recommender.router import router as video_router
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
app.include_router(video_router)
app.include_router(drive_sync_router)
app.include_router(papers_router)


def _wants_json_error(request: Request) -> bool:
    path = (request.url.path or "/").lower()
    if path.startswith("/api/"):
        return True
    accept = (request.headers.get("accept") or "").lower()
    return "application/json" in accept and "text/html" not in accept


def _render_error_page(status_code: int):
    filename = {403: "403.html", 404: "404.html", 500: "500.html"}.get(status_code, "500.html")
    target = BASE_DIR / "pages" / filename
    if target.is_file():
        return FileResponse(target, status_code=status_code, media_type="text/html")
    return JSONResponse({"detail": "An error occurred."}, status_code=status_code)


@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    if _wants_json_error(request):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))
    if exc.status_code in (403, 404):
        return _render_error_page(exc.status_code)
    if exc.status_code >= 500:
        return _render_error_page(500)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(Exception)
async def custom_unhandled_exception_handler(request: Request, exc: Exception):
    if _wants_json_error(request):
        return JSONResponse({"detail": "Something went wrong. Please try again."}, status_code=500)
    return _render_error_page(500)


class SecurityAndCacheMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        orig_path = scope.get("path") or "/"
        raw_path = orig_path.lower()
        query = (scope.get("query_string") or b"").decode("latin-1")
        req_host_hdr = ""
        for hk, hv in scope.get("headers") or ():
            if hk == b"host":
                req_host_hdr = hv.decode("latin-1").strip().lower().split(":", 1)[0]
                break
        if req_host_hdr == "www.btechx.online":
            target_loc = f"https://btechx.online{orig_path}" + (f"?{query}" if query else "")
            resp = RedirectResponse(url=target_loc, status_code=308)
            await resp(scope, receive, send)
            return
        segments = [s for s in raw_path.split("/") if s]
        if (
            (any(s.startswith(".") for s in segments) and raw_path != "/.well-known/llms.txt")
            or (segments and segments[0] in ("backend", "api") and not raw_path.startswith("/api/"))
            or raw_path.startswith("/client_secret")
            or raw_path in ("/main.py", "/requirements.txt", "/vercel.json", "/server.js", "/start-server.bat")
            or raw_path.endswith((".py", ".sql", ".bak", ".log", ".env"))
        ):
            resp = JSONResponse({"detail": "Access denied."}, status_code=403)
            await resp(scope, receive, send)
            return

        method = (scope.get("method") or "GET").upper()
        if raw_path.startswith("/api/") and method in ("POST", "PUT", "PATCH", "DELETE"):
            req_origin = ""
            req_host = ""
            for hk, hv in scope.get("headers") or ():
                if hk == b"origin":
                    req_origin = hv.decode("latin-1").strip().rstrip("/")
                elif hk == b"host":
                    req_host = hv.decode("latin-1").strip()
            if req_origin:
                allowed = {o.rstrip("/") for o in ALLOWED_ORIGINS}
                if req_host:
                    allowed.add(f"https://{req_host}")
                    allowed.add(f"http://{req_host}")
                if req_origin not in allowed:
                    resp = JSONResponse({"detail": "Cross-origin request blocked."}, status_code=403)
                    await resp(scope, receive, send)
                    return

        if raw_path.startswith("/api/"):
            limit = 60 if raw_path == "/api/health" else 120
            action = "api_health" if raw_path == "/api/health" else "api_global"
            limited, retry_after = is_rate_limited(Request(scope), action=action, limit=limit, window_s=60)
            if limited:
                resp = JSONResponse(
                    {"detail": "Too many requests. Please slow down and try again."},
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                )
                await resp(scope, receive, send)
                return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "SAMEORIGIN"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Content-Security-Policy"] = (
                    "default-src 'self' https: data: blob:; "
                    "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net https://unpkg.com https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
                    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
                    "img-src 'self' https: data: blob:; "
                    "font-src 'self' https: data:; "
                    "frame-src 'self' https://drive.google.com https://docs.google.com https://www.youtube.com https://www.youtube-nocookie.com; "
                    "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
                )
                if _IS_PROD:
                    headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                if raw_path.startswith("/api/") or raw_path == "/version.json":
                    headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                    headers["CDN-Cache-Control"] = "no-store"
                    headers["Vercel-CDN-Cache-Control"] = "no-store"
                    headers["Pragma"] = "no-cache"
                    headers["Expires"] = "0"
                elif raw_path.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".woff2")):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable"
                elif raw_path.endswith((".js", ".css")) and "v=" in query:
                    headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
                elif raw_path.endswith((".js", ".css")):
                    headers["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=86400"
                elif raw_path == "/" or raw_path.endswith((".html", ".json")):
                    headers["Cache-Control"] = "no-cache, must-revalidate"
            await send(message)

        await self.app(scope, receive, send_wrapper)


app.add_middleware(SecurityAndCacheMiddleware)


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
    if user and is_db_configured():
        email_u = str(user.get("email") or "")
        uid_u = str(user.get("id") or "")
        prof = get_profile_auth_info(email=email_u, user_id=uid_u)
        if not prof and check_user_exists(email=email_u, user_id=uid_u) is False:
            user = None
    if not user:
        next_target = f"{filename}?{query}" if query else filename
        resp = RedirectResponse(
            url=f"/login.html?next={quote(next_target)}",
            status_code=302,
        )
        for ck in ("btechx_token", "btechx_session", "btechx_refresh", "btechx_drive_token"):
            resp.delete_cookie(key=ck, path="/")
        resp.headers["Cache-Control"] = "private, no-store, max-age=0"
        return resp
    page_path = BASE_DIR / "pages" / filename
    if not page_path.is_file():
        page_path = BASE_DIR / filename
    resp = FileResponse(page_path)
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


@app.get("/xchat.html/{subpage}.html")
def redirect_xchat_relative_page(subpage: str):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", subpage):
        raise HTTPException(status_code=404, detail="Not found")
    return RedirectResponse(url=f"/{subpage}.html", status_code=302)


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
def protected_settings():
    return RedirectResponse(url="/profile.html", status_code=302)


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


def _extract_profile_uuid(profile_ref: str) -> str:
    raw = (profile_ref or "").strip()
    candidate = raw.rsplit("--", 1)[-1] if "--" in raw else raw
    try:
        return str(uuid.UUID(candidate))
    except Exception:
        return ""


def _slugify_name(name: str) -> str:
    cleaned = re.sub(r"[\d*]+", " ", (name or "").strip())
    if not re.search(r"[a-z]", cleaned, re.I):
        return "student"
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned.lower()).strip("-")
    return slug[:48] or "student"


def _mask_numeric_public_name(raw_name: str) -> str:
    clean = (raw_name or "").strip()
    if not clean:
        return "BTechX Student"
    if re.fullmatch(r"\d+", clean):
        return clean[0] + ("*" * max(3, len(clean) - 1)) if len(clean) > 1 else clean
    return re.sub(r"\b(\d)(\d{4,})\b", lambda m: m.group(1) + ("*" * len(m.group(2))), clean)


def _resolve_public_profile(profile_ref: str) -> tuple[str, dict | None]:
    raw_ref = (profile_ref or "").strip()
    if "--" in raw_ref and re.search(r"\d{5,}", raw_ref.split("--", 1)[0]):
        return "not_found", None
    uid = _extract_profile_uuid(raw_ref)
    if not uid:
        return "not_found", None
    prof = get_profile_auth_info(user_id=uid)
    if not prof:
        return "not_found", None
    if prof.get("is_public") is not True:
        return "private", None
    name = _mask_numeric_public_name(str(prof.get("name") or ""))
    college = str(prof.get("college_name") or "").strip()
    course = str(prof.get("course") or "").strip() or "B.Tech"
    branch = str(prof.get("branch") or "").strip()
    year_val = prof.get("year")
    try:
        year_int = int(year_val) if year_val is not None else None
        if year_int is not None and not (1 <= year_int <= 4):
            year_int = None
    except Exception:
        year_int = None
    return "ok", {
        "id": uid,
        "slug": uid,
        "name": name,
        "college_name": college,
        "course": course,
        "branch": branch,
        "year": year_int,
    }


def _year_ordinal(year_int: int | None) -> str:
    return {1: "1st Year", 2: "2nd Year", 3: "3rd Year", 4: "4th Year"}.get(year_int or 0, "Engineering Student")


@app.get("/api/profile/public/{profile_ref}")
def get_public_profile_api(profile_ref: str, request: Request):
    check_rate_limit(request, "public_profile_api", limit=120, window_s=60)
    status_tag, data = _resolve_public_profile(profile_ref)
    if status_tag != "ok" or not data:
        raise HTTPException(
            status_code=403 if status_tag == "private" else 404,
            detail="This profile is private." if status_tag == "private" else "Public profile not found.",
        )
    return JSONResponse({"ok": True, "profile": data}, headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"})


@app.get("/u/{profile_ref}")
def serve_public_profile_page(profile_ref: str, request: Request):
    check_rate_limit(request, "public_profile_page", limit=120, window_s=60)
    status_tag, data = _resolve_public_profile(profile_ref)
    api_check_url = f"/api/profile/public/{quote(profile_ref, safe='')}"
    if status_tag == "private":
        private_html = f"""<!doctype html>
<html lang="en"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/><title>Private Profile | BTechX</title><meta name="robots" content="noindex, nofollow"/><style>body{{margin:0;min-height:100vh;background:#000;color:#fff;font-family:Inter,system-ui,sans-serif;display:grid;place-items:center;padding:20px}}.box{{max-width:440px;width:100%;background:#09090b;border:1px solid rgba(255,255,255,.14);border-radius:18px;padding:28px;text-align:center}}h1{{font-size:1.35rem;margin:0 0 10px}}p{{color:#a1a1aa;font-size:.92rem;line-height:1.6;margin:0 0 20px}}a{{display:inline-block;padding:10px 18px;border-radius:999px;background:#fff;color:#000;text-decoration:none;font-weight:700;font-size:.86rem}}</style></head><body><div class="box"><h1>This Profile is Private</h1><p>This BTechX student profile is set to private. The account owner can enable public visibility anytime from Profile settings.</p><a href="/">Go to BTechX Home</a></div><script>(function(){{var u={json.dumps(api_check_url)};function chk(){{if(document.hidden)return;fetch(u,{{cache:"no-store"}}).then(function(r){{if(r.ok)window.location.reload();}}).catch(function(){{}});}}setInterval(chk,3500);window.addEventListener("focus",chk);document.addEventListener("visibilitychange",chk);}})();</script></body></html>"""
        return HTMLResponse(content=private_html, status_code=403, headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"})
    if status_tag != "ok" or not data:
        raise HTTPException(status_code=404, detail="Public profile not found.")
    if profile_ref != data["slug"]:
        return RedirectResponse(url=f"/u/{data['slug']}", status_code=302)

    name = data["name"]
    college = data["college_name"] or "Not specified"
    course = data["course"] or "B.Tech"
    branch = data["branch"] or "Engineering"
    year_label = _year_ordinal(data["year"])
    canonical_url = f"https://btechx.online/u/{data['slug']}"
    initials = "".join(part[0].upper() for part in name.split()[:2] if part) or "BX"
    year_subjects = {
        1: ["Mathematics I & II", "Physics", "C Programming", "BEE & IEE", "Mechanics"],
        2: ["Discrete Math", "DBMS", "Computer Networks", "Computer Organization", "Chemistry"],
        3: ["Core Engineering", "Algorithms & Systems", "CGU Curriculum"],
        4: ["Final Year Projects", "Specialization", "CGU Curriculum"],
    }.get(data["year"] or 0, ["B.Tech Notes", "Syllabus Tracker", "XChat AI"])
    subject_pills = "".join(f'<span class="pill">{html.escape(s)}</span>' for s in year_subjects)

    title_str = f"{name} — {branch} ({year_label}) | {college} | BTechX"
    desc_str = f"{name} is a {year_label} {course} ({branch}) student at {college} on BTechX India."

    person_ld = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Person",
                "@id": f"{canonical_url}#person",
                "name": name,
                "url": canonical_url,
                "description": desc_str,
                "knowsAbout": [x for x in [course, branch, year_label, "B.Tech Engineering"] if x],
                **({"affiliation": {"@type": "CollegeOrUniversity", "name": data["college_name"]}} if data["college_name"] else {}),
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "BTechX", "item": "https://btechx.online/"},
                    {"@type": "ListItem", "position": 2, "name": name, "item": canonical_url},
                ],
            },
        ],
    }

    esc = html.escape
    ld_json = json.dumps(person_ld, ensure_ascii=False).replace("</", "<\\/")
    page_html = f"""<!doctype html>
<html lang="en-IN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(title_str)}</title>
  <meta name="description" content="{esc(desc_str)}" />
  <meta name="robots" content="index, follow, max-snippet:-1, max-image-preview:large" />
  <link rel="canonical" href="{esc(canonical_url)}" />
  <meta property="og:site_name" content="BTechX" />
  <meta property="og:type" content="profile" />
  <meta property="og:title" content="{esc(title_str)}" />
  <meta property="og:description" content="{esc(desc_str)}" />
  <meta property="og:url" content="{esc(canonical_url)}" />
  <meta property="og:image" content="https://btechx.online/logo.png" />
  <meta name="twitter:card" content="summary" />
  <meta name="twitter:title" content="{esc(title_str)}" />
  <meta name="twitter:description" content="{esc(desc_str)}" />
  <link rel="icon" type="image/png" href="/logo.png" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Dancing+Script:wght@700&family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <script type="application/ld+json">{ld_json}</script>
  <style>
    :root {{ --bg:#000000; --card:#09090b; --card-2:#111114; --border:rgba(255,255,255,0.14); --text:#ffffff; --muted:#a1a1aa; }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ min-height:100vh; background:radial-gradient(circle at 50% 0%, rgba(255,255,255,0.06), transparent 55%), var(--bg); color:var(--text); font-family:Inter,system-ui,-apple-system,sans-serif; display:flex; flex-direction:column; }}
    header {{ border-bottom:1px solid var(--border); padding:14px 28px; display:flex; align-items:center; justify-content:space-between; backdrop-filter:blur(10px); }}
    .brand {{ font-family:"Dancing Script",cursive; font-size:1.9rem; font-weight:700; color:#fff; text-decoration:none; letter-spacing:0.5px; line-height:1; }}
    .nav-links {{ display:flex; gap:20px; font-size:0.88rem; font-weight:500; }}
    .nav-links a {{ color:var(--muted); text-decoration:none; transition:color .18s; }}
    .nav-links a:hover {{ color:#fff; }}
    main {{ flex:1; display:flex; align-items:center; justify-content:center; padding:36px 16px; }}
    .card {{ width:100%; max-width:620px; background:var(--card); border:1px solid var(--border); border-radius:22px; overflow:hidden; box-shadow:0 24px 60px rgba(0,0,0,0.65); }}
    .banner {{ height:88px; background:linear-gradient(120deg, #18181b 0%, #09090b 60%, #1f1f23 100%); border-bottom:1px solid var(--border); position:relative; display:flex; align-items:flex-start; justify-content:flex-end; padding:16px 22px; }}
    .badge {{ font-size:0.72rem; font-weight:600; letter-spacing:0.06em; text-transform:uppercase; color:#e4e4e7; border:1px solid rgba(255,255,255,0.2); background:rgba(0,0,0,0.55); padding:5px 11px; border-radius:999px; }}
    .body {{ padding:0 28px 28px; }}
    .top {{ display:flex; align-items:flex-end; gap:18px; margin-top:-36px; margin-bottom:22px; position:relative; z-index:2; }}
    .avatar {{ width:76px; height:76px; border-radius:50%; background:#ffffff; color:#000000; border:4px solid var(--card); font-weight:800; font-size:1.5rem; display:grid; place-items:center; flex-shrink:0; }}
    .identity {{ padding-bottom:4px; }}
    h1 {{ font-size:1.55rem; font-weight:700; line-height:1.2; letter-spacing:-0.01em; }}
    .sub {{ color:var(--muted); font-size:0.9rem; margin-top:4px; }}
    dl {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-top:8px; }}
    .item {{ background:var(--card-2); border:1px solid rgba(255,255,255,0.09); border-radius:12px; padding:14px 16px; }}
    .item.full {{ grid-column:1 / -1; }}
    dt {{ font-size:0.72rem; text-transform:uppercase; letter-spacing:0.07em; color:var(--muted); margin-bottom:6px; }}
    dd {{ font-size:0.96rem; font-weight:600; color:#fff; word-break:break-word; }}
    .focus {{ margin-top:18px; padding-top:18px; border-top:1px solid var(--border); }}
    .focus-title {{ font-size:0.72rem; text-transform:uppercase; letter-spacing:0.07em; color:var(--muted); margin-bottom:10px; }}
    .pills {{ display:flex; flex-wrap:wrap; gap:8px; }}
    .pill {{ font-size:0.78rem; color:#e4e4e7; background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.12); padding:5px 11px; border-radius:999px; }}
    .privacy-note {{ margin-top:22px; font-size:0.78rem; color:var(--muted); display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; border-top:1px solid var(--border); padding-top:16px; }}
    .cta {{ color:#fff; text-decoration:none; font-weight:600; border:1px solid rgba(255,255,255,0.22); padding:7px 14px; border-radius:999px; font-size:0.8rem; transition:background .18s; }}
    .cta:hover {{ background:rgba(255,255,255,0.1); }}
    @media (max-width:520px) {{ dl {{ grid-template-columns:1fr; }} .body {{ padding:0 18px 22px; }} }}
  </style>
</head>
<body>
  <header>
    <a class="brand" href="/">BTechX</a>
    <nav class="nav-links" aria-label="Primary">
      <a href="/">Notes</a>
      <a href="/syllabus.html">Syllabus</a>
      <a href="/docs.html">Docs</a>
    </nav>
  </header>
  <main>
    <article class="card" itemscope itemtype="https://schema.org/Person">
      <div class="banner"><span class="badge">BTechX Student</span></div>
      <div class="body">
        <div class="top">
          <div class="avatar" aria-hidden="true">{esc(initials)}</div>
          <div class="identity">
            <h1 itemprop="name">{esc(name)}</h1>
            <p class="sub">{esc(year_label)} &middot; {esc(course)}</p>
          </div>
        </div>
        <dl>
          <div class="item full">
            <dt>College / University</dt>
            <dd itemprop="affiliation">{esc(college)}</dd>
          </div>
          <div class="item">
            <dt>Branch</dt>
            <dd>{esc(branch)}</dd>
          </div>
          <div class="item">
            <dt>Academic Year</dt>
            <dd>{esc(year_label)}</dd>
          </div>
          <div class="item full">
            <dt>Course</dt>
            <dd>{esc(course)}</dd>
          </div>
        </dl>
        <div class="focus">
          <div class="focus-title">Current Academic Focus</div>
          <div class="pills">{subject_pills}</div>
        </div>
        <div class="privacy-note">
          <span>Verified Academic Card &middot; Email &amp; Phone Private</span>
          <a class="cta" href="/">Explore BTechX Notes &rarr;</a>
        </div>
      </div>
    </article>
  </main>
  <script>(function(){{var u={json.dumps(api_check_url).replace("</", "<\\/")};var sig={json.dumps(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))).replace("</", "<\\/")};var reloading=false;function chk(){{if(reloading||document.hidden)return;fetch(u,{{cache:"no-store"}}).then(function(r){{if(r.status===403||r.status===404){{reloading=true;window.location.reload();return null;}}return r.ok?r.json():null;}}).then(function(d){{if(!d||!d.profile||reloading)return;var keys=Object.keys(d.profile).sort();var sorted={{}};for(var i=0;i<keys.length;i++)sorted[keys[i]]=d.profile[keys[i]];if(JSON.stringify(sorted)!==sig){{reloading=true;window.location.reload();}}}}).catch(function(){{}});}}setInterval(chk,10000);window.addEventListener("focus",chk);document.addEventListener("visibilitychange",chk);}})();</script>
</body>
</html>"""
    return HTMLResponse(
        content=page_html,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/research-papers")
@app.get("/papers")
def serve_public_research_papers():
    papers = _list_published_papers(limit=100)
    return HTMLResponse(
        content=render_research_papers_directory_html(papers),
        headers={"Cache-Control": "public, max-age=120"},
    )


@app.get("/paper/{paper_id}")
def serve_public_research_paper_detail(paper_id: str):
    paper = get_published_paper_by_id(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Research paper not found.")
    return HTMLResponse(
        content=render_research_paper_detail_html(paper),
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.get("/sitemap.xml")
@app.get("/btechxmap.xml")
def serve_sitemap_alias():
    return Response(
        content=build_dynamic_sitemap_xml(BASE_DIR / "btechxmap.xml"),
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.get("/.well-known/llms.txt")
def serve_well_known_llms():
    return FileResponse(BASE_DIR / "llms.txt", media_type="text/plain; charset=utf-8")


@app.get("/logo.png")
def serve_logo():
    return FileResponse(BASE_DIR / "images" / "logo.png")


@app.get("/article/{file_path:path}")
def serve_article_images(file_path: str):
    root = (BASE_DIR / "images" / "articles").resolve()
    target = (root / file_path).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(target)


@app.get("/1stYearSub/{file_path:path}")
def serve_first_year_pages(file_path: str):
    root = (BASE_DIR / "pages" / "1stYearSub").resolve()
    target = (root / file_path).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(target)


@app.get("/2ndYearSub/{file_path:path}")
def serve_second_year_pages(file_path: str):
    root = (BASE_DIR / "pages" / "2ndYearSub").resolve()
    target = (root / file_path).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(target)


@app.get("/pages/{rest:path}")
def redirect_pages_prefix(rest: str):
    return RedirectResponse(url=f"/{rest}", status_code=302)


@app.get("/{ai_doc}.txt")
def serve_ai_context_docs(ai_doc: str):
    if ai_doc not in ("forchatgpt", "forclaude", "forgemini", "forprometheus", "forsarvam"):
        root_txt = (BASE_DIR / f"{ai_doc}.txt").resolve()
        if root_txt.parent == BASE_DIR.resolve() and root_txt.is_file():
            return FileResponse(root_txt)
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(BASE_DIR / "docs" / "ai" / f"{ai_doc}.txt")


@app.get("/v")
def serve_short_viewer():
    return FileResponse(BASE_DIR / "pages" / "viewer.html")


@app.get("/{page_name}.html")
def serve_public_html_page(page_name: str):
    if page_name == "index":
        return FileResponse(BASE_DIR / "index.html")
    target = (BASE_DIR / "pages" / f"{page_name}.html").resolve()
    pages_root = (BASE_DIR / "pages").resolve()
    if target.parent != pages_root or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(target)


app.mount("/", StaticFiles(directory=str(BASE_DIR), html=True), name="frontend")
