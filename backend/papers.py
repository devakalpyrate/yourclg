"""Research Papers public listing & direct-to-owner-Drive publishing router."""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid
from typing import Optional
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Cookie, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import (
    _create_local_token,
    _get_google_redirect_uri,
    _verify_local_token,
    verify_access_token,
)
from backend.config import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    OWNER_DRIVE_REFRESH_TOKEN,
    RESEARCH_PAPERS_DRIVE_FOLDER_ID,
)
from backend.core.database import (
    _ensure_two_table_schema,
    _is_rest_configured,
    _rest_request,
    get_db_conn,
    is_db_configured,
)
from backend.rate_limit import is_rate_limited

logger = logging.getLogger("btechx.papers")
router = APIRouter(prefix="/api/papers", tags=["research-papers"])

_OWNER_DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
_MAX_PAPER_BYTES = 25 * 1024 * 1024  # 25 MB direct-to-Drive limit
_OWNER_TOK_CACHE: dict[str, object] = {"token": "", "exp": 0.0}


class UploadUrlRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=180)
    description: str = Field(..., min_length=1, max_length=1500)
    file_name: str = Field(..., min_length=5, max_length=160)
    file_size_bytes: int = Field(..., ge=1, le=_MAX_PAPER_BYTES)
    mime_type: str = Field(default="application/pdf", max_length=80)


class PublishPaperRequest(BaseModel):
    upload_token: str = Field(..., min_length=10, max_length=4000)
    drive_file_id: str = Field(..., min_length=10, max_length=120)


def _get_folder_id() -> str:
    return (os.getenv("RESEARCH_PAPERS_DRIVE_FOLDER_ID", "") or RESEARCH_PAPERS_DRIVE_FOLDER_ID).strip()


def _get_owner_refresh_token() -> str:
    return (os.getenv("OWNER_DRIVE_REFRESH_TOKEN", "") or OWNER_DRIVE_REFRESH_TOKEN).strip()


def is_papers_storage_configured() -> bool:
    return bool(_get_folder_id() and _get_owner_refresh_token() and GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)


def _mask_author_name(raw_name: str) -> str:
    clean = (raw_name or "").strip()
    if not clean:
        return "BTechX Student"
    if re.fullmatch(r"\d+", clean):
        return clean[0] + ("*" * max(3, len(clean) - 1)) if len(clean) > 1 else clean
    return re.sub(r"\b(\d)(\d{4,})\b", lambda m: m.group(1) + ("*" * len(m.group(2))), clean)


def _resolve_uploader_name(user: dict) -> str:
    name = str(user.get("name") or "").strip()
    if name and not name.startswith("aes256gcm."):
        return name[:80]
    uid = str(user.get("id") or "").strip()
    if uid and is_db_configured():
        try:
            from backend.core.crypto import decrypt_text

            uuid.UUID(uid)
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        cur.execute("SELECT name FROM public.users WHERE id = %s::uuid LIMIT 1;", (uid,))
                        row = cur.fetchone()
                        if row and str(row[0] or "").strip():
                            dec = str(decrypt_text(str(row[0])) or "").strip()
                            if dec and not dec.startswith("aes256gcm."):
                                return dec[:80]
        except Exception:
            pass
    email = str(user.get("email") or "").strip()
    if email and "@" in email:
        return email.split("@", 1)[0][:80]
    return "BTechX Student"


def _get_owner_access_token() -> Optional[str]:
    now = time.time()
    if _OWNER_TOK_CACHE["token"] and now < float(_OWNER_TOK_CACHE["exp"]) - 60:
        return str(_OWNER_TOK_CACHE["token"])
    refresh_tok = _get_owner_refresh_token()
    if not (refresh_tok and GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        return None
    body = urlencode(
        {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "refresh_token": refresh_tok,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
        tok = str(data.get("access_token") or "")
        if tok:
            _OWNER_TOK_CACHE["token"] = tok
            _OWNER_TOK_CACHE["exp"] = now + int(data.get("expires_in", 3500))
            return tok
    except Exception as exc:
        logger.warning("Owner Drive token refresh failed: %s", exc)
    return None


def _require_user(
    btechx_token: str | None,
    btechx_session: str | None,
    btechx_refresh: str | None,
) -> dict:
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in to publish a research paper.")
    return user


def _list_published_papers(limit: int = 50) -> list[dict]:
    safe_limit = max(1, min(100, int(limit or 50)))
    rows: list[dict] = []
    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        _ensure_two_table_schema(cur)
                        cur.execute(
                            """
                            SELECT id::text, title, description, author_user_id::text, author_name, uploaded_by_name, drive_file_id, file_name, file_size_bytes, storage_path, view_url, download_url, created_at
                            FROM public.research_papers
                            WHERE status = 'published'
                            ORDER BY created_at DESC
                            LIMIT %s;
                            """,
                            (safe_limit,),
                        )
                        for r in cur.fetchall() or []:
                            fid = str(r[6] or "").strip()
                            raw_author = str(r[5] or r[4] or "").strip()
                            stored_view = str(r[10] or "").strip() or (f"https://drive.google.com/file/d/{fid}/preview" if fid else "")
                            stored_dl = str(r[11] or "").strip() or (f"https://drive.google.com/uc?export=download&id={fid}" if fid else "")
                            rows.append({
                                "id": str(r[0]),
                                "title": str(r[1] or ""),
                                "description": str(r[2] or ""),
                                "author_user_id": str(r[3] or ""),
                                "author_name": _mask_author_name(raw_author),
                                "uploaded_by_name": _mask_author_name(raw_author),
                                "file_name": str(r[7] or "paper.pdf"),
                                "file_size_bytes": int(r[8] or 0),
                                "storage_path": str(r[9] or ""),
                                "created_at": r[12].isoformat() if hasattr(r[12], "isoformat") else str(r[12] or ""),
                                "view_url": stored_view,
                                "download_url": stored_dl,
                            })
                        return rows
        except Exception as exc:
            logger.warning("list_published_papers pg failed: %s", exc)
    if _is_rest_configured():
        try:
            res = _rest_request(
                "GET",
                f"research_papers?select=id,title,description,author_user_id,author_name,uploaded_by_name,drive_file_id,file_name,file_size_bytes,storage_path,view_url,download_url,created_at&status=eq.published&order=created_at.desc&limit={safe_limit}",
            )
            if isinstance(res, list):
                for r in res:
                    fid = str(r.get("drive_file_id") or "").strip()
                    raw_author = str(r.get("uploaded_by_name") or r.get("author_name") or "").strip()
                    stored_view = str(r.get("view_url") or "").strip() or (f"https://drive.google.com/file/d/{fid}/preview" if fid else "")
                    stored_dl = str(r.get("download_url") or "").strip() or (f"https://drive.google.com/uc?export=download&id={fid}" if fid else "")
                    rows.append({
                        "id": str(r.get("id") or ""),
                        "title": str(r.get("title") or ""),
                        "description": str(r.get("description") or ""),
                        "author_user_id": str(r.get("author_user_id") or ""),
                        "author_name": _mask_author_name(raw_author),
                        "uploaded_by_name": _mask_author_name(raw_author),
                        "file_name": str(r.get("file_name") or "paper.pdf"),
                        "file_size_bytes": int(r.get("file_size_bytes") or 0),
                        "storage_path": str(r.get("storage_path") or ""),
                        "created_at": str(r.get("created_at") or ""),
                        "view_url": stored_view,
                        "download_url": stored_dl,
                    })
        except Exception as exc:
            logger.warning("list_published_papers rest failed: %s", exc)
    return rows


def _insert_published_paper(
    *,
    title: str,
    description: str,
    author_user_id: str,
    author_name: str,
    uploaded_by_name: str,
    drive_file_id: str,
    file_name: str,
    file_size_bytes: int,
    storage_path: str,
    view_url: str,
    download_url: str,
) -> Optional[dict]:
    if not is_db_configured():
        return None
    uid_param = author_user_id if author_user_id else None
    try:
        if uid_param:
            uuid.UUID(uid_param)
    except Exception:
        uid_param = None
    try:
        with get_db_conn() as conn:
            if conn is not None:
                with conn.cursor() as cur:
                    _ensure_two_table_schema(cur)
                    cur.execute(
                        """
                        INSERT INTO public.research_papers
                            (title, description, author_user_id, author_name, uploaded_by_name, drive_file_id, file_name, file_size_bytes, storage_path, view_url, download_url, status)
                        VALUES (%s, %s, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, 'published')
                        RETURNING id::text, created_at;
                        """,
                        (title, description, uid_param, author_name, uploaded_by_name, drive_file_id, file_name, int(file_size_bytes), storage_path, view_url, download_url),
                    )
                    row = cur.fetchone()
                    if row:
                        return {
                            "id": str(row[0]),
                            "title": title,
                            "description": description,
                            "author_user_id": uid_param or "",
                            "author_name": _mask_author_name(author_name),
                            "uploaded_by_name": _mask_author_name(uploaded_by_name),
                            "file_name": file_name,
                            "file_size_bytes": int(file_size_bytes),
                            "storage_path": storage_path,
                            "created_at": row[1].isoformat() if hasattr(row[1], "isoformat") else str(row[1] or ""),
                            "view_url": view_url,
                            "download_url": download_url,
                        }
    except Exception as exc:
        logger.warning("insert_published_paper pg failed: %s", exc)
    if _is_rest_configured():
        try:
            payload = {
                "title": title,
                "description": description,
                "author_name": author_name,
                "uploaded_by_name": uploaded_by_name,
                "drive_file_id": drive_file_id,
                "file_name": file_name,
                "file_size_bytes": int(file_size_bytes),
                "storage_path": storage_path,
                "view_url": view_url,
                "download_url": download_url,
                "status": "published",
            }
            if uid_param:
                payload["author_user_id"] = uid_param
            res = _rest_request("POST", "research_papers", payload, prefer="return=representation")
            if isinstance(res, list) and res:
                r = res[0]
                return {
                    "id": str(r.get("id") or ""),
                    "title": title,
                    "description": description,
                    "author_user_id": uid_param or "",
                    "author_name": _mask_author_name(author_name),
                    "uploaded_by_name": _mask_author_name(uploaded_by_name),
                    "file_name": file_name,
                    "file_size_bytes": int(file_size_bytes),
                    "storage_path": storage_path,
                    "created_at": str(r.get("created_at") or ""),
                    "view_url": view_url,
                    "download_url": download_url,
                }
        except Exception as exc:
            logger.warning("insert_published_paper rest failed: %s", exc)
    return None


@router.get("")
def get_research_papers(limit: int = 50):
    """Public endpoint returning published research papers (available to all users)."""
    return {
        "ok": True,
        "configured": is_papers_storage_configured(),
        "papers": _list_published_papers(limit=limit),
    }


@router.get("/owner-oauth/start")
def owner_drive_oauth_start(request: Request):
    """Localhost-only helper to authorize btechx.support@gmail.com once for OWNER_DRIVE_REFRESH_TOKEN."""
    host = (request.url.hostname or "").lower()
    if os.getenv("VERCEL") or host not in ("127.0.0.1", "localhost"):
        raise HTTPException(status_code=404, detail="Not found.")
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Google OAuth is not configured.")
    redirect_uri = _get_google_redirect_uri(request)
    nonce = secrets.token_hex(10)
    state_token = _create_local_token(
        {"oauth_nonce": nonce, "purpose": "owner_papers_drive"},
        ttl_seconds=600,
    )
    params = urlencode(
        {
            "client_id": GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": _OWNER_DRIVE_SCOPE,
            "state": state_token,
            "access_type": "offline",
            "prompt": "consent",
            "login_hint": "btechx.support@gmail.com",
            "include_granted_scopes": "true",
        }
    )
    from fastapi.responses import RedirectResponse

    resp = RedirectResponse(url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}", status_code=302)
    resp.set_cookie(key="btechx_oauth_state", value=nonce, httponly=True, samesite="lax", max_age=600, path="/")
    return resp


@router.post("/upload-url")
def create_paper_upload_url(
    body: UploadUrlRequest,
    request: Request,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    uid = str(user.get("id") or user.get("email") or "")
    limited, retry_after = is_rate_limited(request, action="paper_upload", limit=5, window_s=3600, subject=uid)
    if limited:
        raise HTTPException(status_code=429, detail="Upload limit reached. Please try again later.", headers={"Retry-After": str(retry_after)})

    if not body.file_name.strip().lower().endswith(".pdf") or body.mime_type.strip().lower() != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are allowed.")

    folder_id = _get_folder_id()
    if not folder_id or not is_papers_storage_configured():
        raise HTTPException(status_code=503, detail="Research paper cloud storage is not configured yet.")

    access_token = _get_owner_access_token()
    if not access_token:
        raise HTTPException(status_code=502, detail="Could not authorize cloud storage upload.")

    from datetime import datetime, timezone

    raw_base = re.sub(r"\.pdf$", "", body.file_name.strip(), flags=re.IGNORECASE)
    safe_base = re.sub(r"[^A-Za-z0-9_-]+", "_", raw_base).strip("_")[:60] or "paper"
    now_dt = datetime.now(timezone.utc)
    ms = round((now_dt.microsecond / 1_000_000) * 1000)  # 0000..1000
    safe_filename = f"{safe_base}_{now_dt.strftime('%Y%m%d_%H%M%S')}_{ms:04d}.pdf"

    req_origin = (request.headers.get("origin") or f"{request.url.scheme}://{request.url.netloc}").strip()
    meta_payload = json.dumps({
        "name": safe_filename,
        "mimeType": "application/pdf",
        "parents": [folder_id],
        "description": body.title.strip()[:180],
    }).encode("utf-8")
    init_headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "application/pdf",
        "X-Upload-Content-Length": str(body.file_size_bytes),
    }
    if req_origin:
        init_headers["Origin"] = req_origin

    req = urllib.request.Request(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,size,mimeType",
        data=meta_payload,
        headers=init_headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            upload_url = str(resp.headers.get("Location") or "")
    except Exception as exc:
        logger.warning("Drive resumable session creation failed: %s", exc)
        raise HTTPException(status_code=502, detail="Failed to initialize direct cloud upload.")

    if not upload_url:
        raise HTTPException(status_code=502, detail="Cloud upload session URL was not returned.")

    uploader_name = _resolve_uploader_name(user)
    upload_token = _create_local_token(
        {
            "purpose": "paper_publish",
            "uid": uid,
            "author_name": uploader_name,
            "uploaded_by_name": uploader_name,
            "title": body.title.strip(),
            "description": body.description.strip(),
            "file_name": safe_filename,
        },
        ttl_seconds=900,
    )
    return {"ok": True, "upload_url": upload_url, "upload_token": upload_token}


@router.post("/publish")
def publish_research_paper(
    body: PublishPaperRequest,
    request: Request,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    uid = str(user.get("id") or user.get("email") or "")
    limited, retry_after = is_rate_limited(request, action="paper_publish", limit=10, window_s=3600, subject=uid)
    if limited:
        raise HTTPException(status_code=429, detail="Publish rate limit reached. Please try again later.", headers={"Retry-After": str(retry_after)})
    claims = _verify_local_token(body.upload_token)
    if not claims or claims.get("purpose") != "paper_publish" or str(claims.get("uid") or "") != uid:
        raise HTTPException(status_code=400, detail="Invalid or expired upload session.")

    fid = body.drive_file_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,120}", fid):
        raise HTTPException(status_code=400, detail="Invalid uploaded file reference.")

    access_token = _get_owner_access_token()
    if not access_token:
        raise HTTPException(status_code=502, detail="Cloud storage authorization unavailable.")

    # Prevent replay of the same drive_file_id across multiple publish calls
    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        _ensure_two_table_schema(cur)
                        cur.execute("SELECT 1 FROM public.research_papers WHERE drive_file_id = %s LIMIT 1;", (fid,))
                        if cur.fetchone():
                            raise HTTPException(status_code=409, detail="This paper has already been published.")
        except HTTPException:
            raise
        except Exception:
            pass

    folder_id = _get_folder_id()
    verify_req = urllib.request.Request(
        f"https://www.googleapis.com/drive/v3/files/{quote(fid, safe='')}?fields=id,name,size,mimeType,parents",
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(verify_req, timeout=8) as r:
            fmeta = json.loads(r.read().decode("utf-8"))
    except Exception as exc:
        logger.warning("Drive file verification failed: %s", exc)
        raise HTTPException(status_code=400, detail="Uploaded file could not be verified in storage.")

    parents = fmeta.get("parents") or []
    mime = str(fmeta.get("mimeType") or "").lower()
    size_bytes = int(fmeta.get("size") or 0)
    if folder_id not in parents or mime != "application/pdf" or size_bytes <= 0 or size_bytes > _MAX_PAPER_BYTES:
        raise HTTPException(status_code=400, detail="Uploaded file must be a valid PDF inside the target storage.")

    # Verify %PDF- magic bytes (first 5 bytes only) before making the file readable
    magic_req = urllib.request.Request(
        f"https://www.googleapis.com/drive/v3/files/{quote(fid, safe='')}?alt=media",
        headers={"Authorization": f"Bearer {access_token}", "Range": "bytes=0-4"},
        method="GET",
    )
    is_real_pdf = False
    try:
        with urllib.request.urlopen(magic_req, timeout=8) as mr:
            is_real_pdf = mr.read(5).startswith(b"%PDF-")
    except Exception:
        is_real_pdf = False
    if not is_real_pdf:
        try:
            del_req = urllib.request.Request(
                f"https://www.googleapis.com/drive/v3/files/{quote(fid, safe='')}",
                headers={"Authorization": f"Bearer {access_token}"},
                method="DELETE",
            )
            urllib.request.urlopen(del_req, timeout=6).close()
        except Exception:
            pass
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF document.")

    # Grant public read permission ONLY on this single file (parent folder stays Private/Restricted)
    perm_req = urllib.request.Request(
        f"https://www.googleapis.com/drive/v3/files/{quote(fid, safe='')}/permissions",
        data=json.dumps({"role": "reader", "type": "anyone"}).encode("utf-8"),
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(perm_req, timeout=8):
            pass
    except Exception as exc:
        logger.warning("Drive file permission update failed: %s", exc)
        raise HTTPException(status_code=502, detail="Could not publish file readability.")

    final_file_name = str(claims.get("file_name") or fmeta.get("name") or "paper.pdf")[:160]
    uploader_name = str(claims.get("uploaded_by_name") or claims.get("author_name") or _resolve_uploader_name(user) or "BTechX Student")[:80]
    storage_path = f"gdrive://{folder_id}/{fid}/{final_file_name}"
    view_url = f"https://drive.google.com/file/d/{fid}/preview"
    download_url = f"https://drive.google.com/uc?export=download&id={fid}"

    paper = _insert_published_paper(
        title=str(claims.get("title") or "Untitled Paper")[:180],
        description=str(claims.get("description") or "")[:1500],
        author_user_id=str(user.get("id") or ""),
        author_name=uploader_name,
        uploaded_by_name=uploader_name,
        drive_file_id=fid,
        file_name=final_file_name,
        file_size_bytes=size_bytes,
        storage_path=storage_path,
        view_url=view_url,
        download_url=download_url,
    )
    if not paper:
        raise HTTPException(status_code=503, detail="Could not save research paper metadata right now.")
    return {"ok": True, "paper": paper}


@router.post("/{paper_id}/report")
def report_research_paper(paper_id: str, request: Request):
    limited, retry_after = is_rate_limited(request, action="paper_report", limit=10, window_s=3600)
    if limited:
        raise HTTPException(status_code=429, detail="Too many reports.", headers={"Retry-After": str(retry_after)})
    try:
        pid = str(uuid.UUID(paper_id.strip()))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid paper ID.")
    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE public.research_papers SET reports_count = reports_count + 1 WHERE id = %s::uuid;",
                            (pid,),
                        )
        except Exception:
            pass
    return {"ok": True}
