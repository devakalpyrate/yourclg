"""Research Papers public listing & direct-to-owner-Drive publishing router."""
from __future__ import annotations

import html
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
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


def get_published_paper_by_id(paper_id: str) -> Optional[dict]:
    try:
        pid = str(uuid.UUID((paper_id or "").strip()))
    except Exception:
        return None
    if is_db_configured():
        try:
            with get_db_conn() as conn:
                if conn is not None:
                    with conn.cursor() as cur:
                        _ensure_two_table_schema(cur)
                        cur.execute(
                            """
                            SELECT id::text, title, description, author_user_id::text, author_name, uploaded_by_name,
                                   drive_file_id, file_name, file_size_bytes, storage_path, view_url, download_url, created_at
                            FROM public.research_papers
                            WHERE id = %s::uuid AND status = 'published'
                            LIMIT 1;
                            """,
                            (pid,),
                        )
                        r = cur.fetchone()
                        if r:
                            fid = str(r[6] or "").strip()
                            raw_author = str(r[5] or r[4] or "").strip()
                            return {
                                "id": str(r[0]),
                                "title": str(r[1] or ""),
                                "description": str(r[2] or ""),
                                "author_user_id": str(r[3] or ""),
                                "author_name": _mask_author_name(raw_author),
                                "uploaded_by_name": _mask_author_name(raw_author),
                                "file_name": str(r[7] or "paper.pdf"),
                                "file_size_bytes": int(r[8] or 0),
                                "storage_path": str(r[9] or ""),
                                "view_url": str(r[10] or "").strip() or (f"https://drive.google.com/file/d/{fid}/preview" if fid else ""),
                                "download_url": str(r[11] or "").strip() or (f"https://drive.google.com/uc?export=download&id={fid}" if fid else ""),
                                "created_at": r[12].isoformat() if hasattr(r[12], "isoformat") else str(r[12] or ""),
                            }
        except Exception as exc:
            logger.warning("get_published_paper_by_id pg failed: %s", exc)
    if _is_rest_configured():
        try:
            res = _rest_request(
                "GET",
                f"research_papers?select=id,title,description,author_user_id,author_name,uploaded_by_name,drive_file_id,file_name,file_size_bytes,storage_path,view_url,download_url,created_at&id=eq.{quote(pid, safe='')}&status=eq.published&limit=1",
            )
            if isinstance(res, list) and res:
                r = res[0]
                fid = str(r.get("drive_file_id") or "").strip()
                raw_author = str(r.get("uploaded_by_name") or r.get("author_name") or "").strip()
                return {
                    "id": str(r.get("id") or ""),
                    "title": str(r.get("title") or ""),
                    "description": str(r.get("description") or ""),
                    "author_user_id": str(r.get("author_user_id") or ""),
                    "author_name": _mask_author_name(raw_author),
                    "uploaded_by_name": _mask_author_name(raw_author),
                    "file_name": str(r.get("file_name") or "paper.pdf"),
                    "file_size_bytes": int(r.get("file_size_bytes") or 0),
                    "storage_path": str(r.get("storage_path") or ""),
                    "view_url": str(r.get("view_url") or "").strip() or (f"https://drive.google.com/file/d/{fid}/preview" if fid else ""),
                    "download_url": str(r.get("download_url") or "").strip() or (f"https://drive.google.com/uc?export=download&id={fid}" if fid else ""),
                    "created_at": str(r.get("created_at") or ""),
                }
        except Exception as exc:
            logger.warning("get_published_paper_by_id rest failed: %s", exc)
    return None


def _format_size_mb(size_bytes: int) -> str:
    mb = max(0.01, (int(size_bytes or 0)) / (1024 * 1024))
    return f"{mb:.2f} MB"


def _iso_date_part(raw_ts: str, fallback: str = "2026-12-25") -> str:
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", (raw_ts or "").strip())
    return m.group(1) if m else fallback


def render_research_papers_directory_html(papers: list[dict]) -> str:
    canonical = "https://btechx.online/research-papers"
    page_title = "Research Papers in BTechX — Free Student & Academic PDFs | BTechX"
    meta_desc = (
        "Explore, read, and download free research papers in BTechX. "
        "Student and academic research PDFs on AI, Computer Science, and Engineering published on BTechX."
    )
    items_ld = []
    cards_html = []
    for idx, p in enumerate(papers, start=1):
        pid = str(p.get("id") or "").strip()
        title = str(p.get("title") or "Untitled Paper").strip()
        desc = str(p.get("description") or "").strip()
        author = str(p.get("uploaded_by_name") or p.get("author_name") or "BTechX Student").strip()
        size_txt = _format_size_mb(int(p.get("file_size_bytes") or 0))
        pub_date = _iso_date_part(str(p.get("created_at") or ""))
        paper_url = f"https://btechx.online/paper/{quote(pid, safe='')}"
        dl_url = str(p.get("download_url") or "").strip()
        items_ld.append({
            "@type": "ListItem",
            "position": idx,
            "url": paper_url,
            "name": title,
        })
        cards_html.append(
            f'<article class="paper-card">'
            f'<div class="paper-top">'
            f'<div><h2 class="paper-title"><a href="/paper/{html.escape(pid, quote=True)}">{html.escape(title)}</a></h2>'
            f'<p class="paper-desc">{html.escape(desc)}</p></div>'
            f'<span class="paper-author">{html.escape(author)}</span>'
            f'</div>'
            f'<div class="paper-foot">'
            f'<span class="paper-meta">PDF &middot; {html.escape(size_txt)} &middot; {html.escape(pub_date)}</span>'
            f'<div class="paper-actions">'
            f'<a class="btn-primary" href="/paper/{html.escape(pid, quote=True)}">Read Paper</a>'
            + (f'<a class="btn-ghost" href="{html.escape(dl_url, quote=True)}" target="_blank" rel="noopener">Download PDF</a>' if dl_url else "")
            + f'</div></div></article>'
        )
    json_ld = json.dumps({
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "Research Papers in BTechX",
        "description": meta_desc,
        "url": canonical,
        "publisher": {"@type": "Organization", "name": "BTechX", "url": "https://btechx.online"},
        "mainEntity": {"@type": "ItemList", "itemListElement": items_ld},
    }, ensure_ascii=False).replace("</", "<\\/")

    cards_block = "\n".join(cards_html) if cards_html else '<p class="empty">No published research papers yet. Be the first to publish in BTechX!</p>'
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(page_title)}</title>
  <meta name="description" content="{html.escape(meta_desc, quote=True)}" />
  <meta name="keywords" content="research paper in BTechX, BTechX research papers, BTechX PDFs, AI research paper BTechX, engineering research papers" />
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1" />
  <link rel="canonical" href="{canonical}" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="BTechX" />
  <meta property="og:title" content="{html.escape(page_title, quote=True)}" />
  <meta property="og:description" content="{html.escape(meta_desc, quote=True)}" />
  <meta property="og:url" content="{canonical}" />
  <meta property="og:image" content="https://btechx.online/logo.png" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{html.escape(page_title, quote=True)}" />
  <meta name="twitter:description" content="{html.escape(meta_desc, quote=True)}" />
  <script type="application/ld+json">{json_ld}</script>
  <style>
    :root {{ color-scheme: dark; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: Inter, system-ui, -apple-system, sans-serif; background: #090b10; color: #f1f5f9; line-height: 1.55; }}
    .wrap {{ max-width: 980px; margin: 0 auto; padding: 32px 20px 64px; }}
    .nav {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 32px; gap: 12px; flex-wrap: wrap; }}
    .brand {{ color: #fff; text-decoration: none; font-weight: 800; font-size: 1.15rem; letter-spacing: -0.02em; }}
    .nav-links {{ display: flex; gap: 14px; align-items: center; }}
    .nav-links a {{ color: #cbd5e1; text-decoration: none; font-size: 0.92rem; }}
    .nav-links a:hover {{ color: #fff; }}
    h1 {{ font-size: clamp(1.7rem, 3.2vw, 2.35rem); margin: 0 0 10px; letter-spacing: -0.03em; }}
    .lead {{ color: #94a3b8; margin: 0 0 26px; max-width: 720px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }}
    .paper-card {{ background: #111520; border: 1px solid rgba(255,255,255,0.1); border-radius: 14px; padding: 16px; display: flex; flex-direction: column; justify-content: space-between; gap: 12px; }}
    .paper-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }}
    .paper-title {{ margin: 0 0 6px; font-size: 1.05rem; line-height: 1.35; }}
    .paper-title a {{ color: #fff; text-decoration: none; }}
    .paper-title a:hover {{ text-decoration: underline; }}
    .paper-desc {{ margin: 0; color: #94a3b8; font-size: 0.88rem; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }}
    .paper-author {{ color: #cbd5e1; font-size: 0.8rem; font-weight: 600; white-space: nowrap; }}
    .paper-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; border-top: 1px solid rgba(255,255,255,0.08); padding-top: 10px; }}
    .paper-meta {{ font-size: 0.78rem; color: #94a3b8; }}
    .paper-actions {{ display: flex; gap: 8px; }}
    .btn-primary, .btn-ghost {{ text-decoration: none; font-size: 0.8rem; font-weight: 600; padding: 6px 12px; border-radius: 999px; }}
    .btn-primary {{ background: #fff; color: #090b10; }}
    .btn-ghost {{ border: 1px solid rgba(255,255,255,0.2); color: #e2e8f0; }}
    .empty {{ color: #94a3b8; }}
  </style>
</head>
<body>
  <main class="wrap">
    <nav class="nav">
      <a class="brand" href="/">BTechX</a>
      <div class="nav-links">
        <a href="/">Home</a>
        <a href="/syllabus.html">Syllabus</a>
        <a href="/articles.html#r-paper">Publish Paper</a>
      </div>
    </nav>
    <h1>Research Papers in BTechX</h1>
    <p class="lead">Open-access student and academic research papers published on BTechX. Read online or download PDFs for free.</p>
    <section class="grid" aria-label="Published research papers in BTechX">
      {cards_block}
    </section>
  </main>
</body>
</html>"""


def render_research_paper_detail_html(paper: dict) -> str:
    pid = str(paper.get("id") or "").strip()
    title = str(paper.get("title") or "Untitled Research Paper").strip()
    desc = str(paper.get("description") or "Research paper published on BTechX.").strip()
    author = str(paper.get("uploaded_by_name") or paper.get("author_name") or "BTechX Student").strip()
    size_txt = _format_size_mb(int(paper.get("file_size_bytes") or 0))
    pub_iso = str(paper.get("created_at") or "")
    pub_date = _iso_date_part(pub_iso)
    scholar_date = pub_date.replace("-", "/")
    canonical = f"https://btechx.online/paper/{quote(pid, safe='')}"
    view_url = str(paper.get("view_url") or "").strip()
    dl_url = str(paper.get("download_url") or "").strip()
    meta_desc = f"{desc[:155]} — Read and download this research paper in BTechX by {author}."
    page_title = f"{title} — Research Paper in BTechX"
    scholar_ld = json.dumps({
        "@context": "https://schema.org",
        "@type": "ScholarlyArticle",
        "headline": title,
        "name": title,
        "description": desc,
        "url": canonical,
        "datePublished": pub_iso or pub_date,
        "isAccessibleForFree": True,
        "encodingFormat": "application/pdf",
        "author": {"@type": "Person", "name": author},
        "publisher": {"@type": "Organization", "name": "BTechX", "url": "https://btechx.online"},
    }, ensure_ascii=False).replace("</", "<\\/")

    iframe_block = (
        f'<iframe class="pdf-frame" src="{html.escape(view_url, quote=True)}" title="{html.escape(title, quote=True)}" loading="lazy"></iframe>'
        if view_url else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(page_title)}</title>
  <meta name="description" content="{html.escape(meta_desc, quote=True)}" />
  <meta name="keywords" content="{html.escape(title, quote=True)}, research paper in BTechX, {html.escape(author, quote=True)}, BTechX research paper" />
  <meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1" />
  <link rel="canonical" href="{canonical}" />
  <meta name="citation_title" content="{html.escape(title, quote=True)}" />
  <meta name="citation_author" content="{html.escape(author, quote=True)}" />
  <meta name="citation_publication_date" content="{html.escape(scholar_date, quote=True)}" />
  <meta name="citation_publisher" content="BTechX" />
  <meta name="citation_abstract_html_url" content="{canonical}" />
  {f'<meta name="citation_pdf_url" content="{html.escape(dl_url, quote=True)}" />' if dl_url else ''}
  <meta property="og:type" content="article" />
  <meta property="og:site_name" content="BTechX" />
  <meta property="og:title" content="{html.escape(page_title, quote=True)}" />
  <meta property="og:description" content="{html.escape(meta_desc, quote=True)}" />
  <meta property="og:url" content="{canonical}" />
  <meta property="og:image" content="https://btechx.online/logo.png" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{html.escape(page_title, quote=True)}" />
  <meta name="twitter:description" content="{html.escape(meta_desc, quote=True)}" />
  <script type="application/ld+json">{scholar_ld}</script>
  <style>
    :root {{ color-scheme: dark; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: Inter, system-ui, -apple-system, sans-serif; background: #090b10; color: #f1f5f9; line-height: 1.6; }}
    .wrap {{ max-width: 960px; margin: 0 auto; padding: 28px 20px 60px; }}
    .crumb {{ display: flex; gap: 10px; font-size: 0.88rem; color: #94a3b8; margin-bottom: 22px; flex-wrap: wrap; }}
    .crumb a {{ color: #cbd5e1; text-decoration: none; }}
    .crumb a:hover {{ text-decoration: underline; }}
    .card {{ background: #111520; border: 1px solid rgba(255,255,255,0.1); border-radius: 16px; padding: 24px; margin-bottom: 20px; }}
    h1 {{ margin: 0 0 10px; font-size: clamp(1.5rem, 3vw, 2.1rem); letter-spacing: -0.02em; }}
    .meta {{ color: #94a3b8; font-size: 0.9rem; margin-bottom: 16px; }}
    .desc {{ color: #e2e8f0; margin: 0 0 20px; white-space: pre-wrap; }}
    .actions {{ display: flex; gap: 10px; flex-wrap: wrap; }}
    .btn-primary, .btn-ghost {{ text-decoration: none; font-size: 0.9rem; font-weight: 600; padding: 9px 18px; border-radius: 999px; }}
    .btn-primary {{ background: #fff; color: #090b10; }}
    .btn-ghost {{ border: 1px solid rgba(255,255,255,0.2); color: #e2e8f0; }}
    .pdf-frame {{ width: 100%; height: 78vh; min-height: 520px; border: 1px solid rgba(255,255,255,0.12); border-radius: 14px; background: #0f131d; }}
  </style>
</head>
<body>
  <main class="wrap">
    <nav class="crumb" aria-label="Breadcrumb">
      <a href="/">BTechX</a> <span>/</span>
      <a href="/research-papers">Research Papers in BTechX</a> <span>/</span>
      <span>{html.escape(title)}</span>
    </nav>
    <article class="card">
      <h1>{html.escape(title)}</h1>
      <div class="meta">Author: <strong>{html.escape(author)}</strong> &middot; Published: {html.escape(pub_date)} &middot; PDF &middot; {html.escape(size_txt)}</div>
      <p class="desc">{html.escape(desc)}</p>
      <div class="actions">
        {f'<a class="btn-primary" href="{html.escape(view_url, quote=True)}" target="_blank" rel="noopener">Open PDF Reader</a>' if view_url else ''}
        {f'<a class="btn-ghost" href="{html.escape(dl_url, quote=True)}" target="_blank" rel="noopener">Download PDF</a>' if dl_url else ''}
        <a class="btn-ghost" href="/research-papers">All Research Papers</a>
      </div>
    </article>
    {iframe_block}
  </main>
</body>
</html>"""


def build_dynamic_sitemap_xml(base_xml_path: Path) -> str:
    base_xml = base_xml_path.read_text(encoding="utf-8")
    papers = _list_published_papers(limit=100)
    latest_date = _iso_date_part(str(papers[0].get("created_at") or "")) if papers else "2026-12-25"
    extra_entries = [
        f"""  <url>
    <loc>https://btechx.online/research-papers</loc>
    <lastmod>{html.escape(latest_date)}</lastmod>
    <changefreq>daily</changefreq>
    <priority>0.9</priority>
  </url>"""
    ]
    for p in papers:
        pid = str(p.get("id") or "").strip()
        if not pid:
            continue
        pdate = _iso_date_part(str(p.get("created_at") or ""), latest_date)
        extra_entries.append(
            f"""  <url>
    <loc>https://btechx.online/paper/{quote(pid, safe='')}</loc>
    <lastmod>{html.escape(pdate)}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>0.8</priority>
  </url>"""
        )
    injection = "\n".join(extra_entries) + "\n</urlset>\n"
    if "</urlset>" in base_xml:
        return base_xml.rsplit("</urlset>", 1)[0].rstrip() + "\n" + injection
    return base_xml + "\n" + injection
