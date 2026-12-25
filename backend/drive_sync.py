import hashlib
import json
import logging
import os
import secrets
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from backend.auth import (
    _create_local_token,
    _get_public_base_url,
    _verify_local_token,
    verify_access_token,
)
from backend.config import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET
from backend.db import (
    get_user_account_epoch,
    get_user_drive_status_snapshot,
    get_user_drive_tokens,
    get_user_xchat_chat_count,
    save_user_drive_tokens,
    save_user_xchat_chat_count,
)
from backend.rate_limit import is_rate_limited

router = APIRouter(prefix="/api/xchat/drive", tags=["xchat-drive"])
logger = logging.getLogger("btechx.drive")

_DRIVE_COOKIE = "btechx_drive_token"
_BACKUP_FILENAME = "btechx_xchat_backup.json"
_DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.appdata"
_COOKIE_MAX_AGE = 60 * 60 * 24 * 90  # 90 days
_DRIVE_TOK_CACHE: dict[str, tuple[float, Optional[dict]]] = {}
_DRIVE_TOK_CACHE_TTL_S = 60.0


class DriveSyncPayload(BaseModel):
    threads: List[Dict[str, Any]] = Field(default_factory=list, max_length=60)
    memory: str = Field(default="", max_length=1500)
    deleted_ids: List[str] = Field(default_factory=list, max_length=200)


def _require_user(
    btechx_token: str | None,
    btechx_session: str | None,
    btechx_refresh: str | None,
) -> dict:
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if not user:
        raise HTTPException(status_code=401, detail="Please sign in first.")
    return user


def _set_drive_cookie(resp: Response, request: Request, payload: dict) -> None:
    base_url = _get_public_base_url(request)
    is_https = bool(os.getenv("VERCEL")) or base_url.startswith("https://")
    token = _create_local_token(payload, ttl_seconds=_COOKIE_MAX_AGE)
    resp.set_cookie(
        key=_DRIVE_COOKIE,
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=_COOKIE_MAX_AGE,
        path="/",
    )


def _refresh_google_access_token(refresh_token: str) -> Optional[dict]:
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and refresh_token):
        return None
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=urlencode(
            {
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _get_valid_drive_token(
    request: Request,
    response: Response,
    drive_cookie: Optional[str],
    user_id: str,
) -> Optional[str]:
    data = None
    if drive_cookie:
        parsed = _verify_local_token(drive_cookie)
        if parsed and str(parsed.get("uid", "")) == str(user_id):
            data = parsed

    if not data:
        now = time.time()
        cached = _DRIVE_TOK_CACHE.get(str(user_id))
        if cached and now < cached[0]:
            db_tok = cached[1]
        else:
            db_tok = get_user_drive_tokens(user_id)
            _DRIVE_TOK_CACHE[str(user_id)] = (now + _DRIVE_TOK_CACHE_TTL_S, db_tok)
        if db_tok and str(db_tok.get("uid", "")) == str(user_id):
            data = db_tok
            _set_drive_cookie(response, request, data)

    if not data:
        return None

    access_token = str(data.get("access_token") or "")
    refresh_token = str(data.get("refresh_token") or "")
    expires_at = float(data.get("drive_exp") or 0)

    if access_token and time.time() < expires_at - 60:
        return access_token

    if refresh_token:
        refreshed = _refresh_google_access_token(refresh_token)
        if refreshed and refreshed.get("access_token"):
            new_access = str(refreshed["access_token"])
            new_exp = time.time() + int(refreshed.get("expires_in", 3500))
            updated_payload = {
                "uid": user_id,
                "access_token": new_access,
                "refresh_token": refresh_token,
                "drive_exp": new_exp,
            }
            _set_drive_cookie(response, request, updated_payload)
            save_user_drive_tokens(user_id, updated_payload)
            _DRIVE_TOK_CACHE[str(user_id)] = (time.time() + _DRIVE_TOK_CACHE_TTL_S, updated_payload)
            return new_access
    return None


def _backup_filename_for_user(uid: str) -> str:
    """Return a unique per-user backup filename so multiple BTechX accounts never collide on one Drive."""
    clean = str(uid or "").strip()
    if not clean:
        return _BACKUP_FILENAME
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:16]
    return f"btechx_xchat_backup_{digest}.json"


def store_drive_tokens_for_user(
    request: Request,
    response: Optional[Response],
    uid: str,
    access_token: str,
    refresh_token: str = "",
    expires_in: int = 3500,
) -> None:
    """Persist Drive OAuth tokens in DB cache/Postgres and optionally set the Drive cookie."""
    clean_uid = str(uid or "").strip()
    if not (clean_uid and access_token):
        return
    prev = get_user_drive_tokens(clean_uid) or {}
    effective_refresh = refresh_token or str(prev.get("refresh_token") or "")
    payload = {
        "uid": clean_uid,
        "access_token": access_token,
        "refresh_token": effective_refresh,
        "drive_exp": time.time() + int(expires_in or 3500),
    }
    try:
        save_user_drive_tokens(clean_uid, payload)
    except Exception:
        pass
    _DRIVE_TOK_CACHE[clean_uid] = (time.time() + _DRIVE_TOK_CACHE_TTL_S, payload)
    if response is not None:
        _set_drive_cookie(response, request, payload)


def _find_backup_file_id(access_token: str, filename: str = _BACKUP_FILENAME) -> Optional[str]:
    query = urlencode(
        {
            "spaces": "appDataFolder",
            "q": f"name='{filename}' and trashed=false",
            "fields": "files(id,name,modifiedTime)",
            "pageSize": 1,
        }
    )
    req = urllib.request.Request(
        f"https://www.googleapis.com/drive/v3/files?{query}",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    with urllib.request.urlopen(req, timeout=12) as r:
        files = json.loads(r.read().decode("utf-8")).get("files") or []
    return files[0]["id"] if files else None


def delete_drive_backup_with_status(user_id: str, drive_cookie: Optional[str] = None) -> dict:
    """Delete the user's XChat backup file from Google Drive with retry and return structured status."""
    data = None
    if drive_cookie:
        parsed = _verify_local_token(drive_cookie)
        if parsed and str(parsed.get("uid", "")) == str(user_id):
            data = parsed
    if not data:
        db_tok = get_user_drive_tokens(user_id)
        if db_tok and str(db_tok.get("uid", "")) == str(user_id):
            data = db_tok

    had_tokens = bool(data and (data.get("access_token") or data.get("refresh_token")))
    deleted_remote = False
    last_error = ""
    if data:
        access_token = str(data.get("access_token") or "")
        refresh_token = str(data.get("refresh_token") or "")
        expires_at = float(data.get("drive_exp") or 0)
        if not (access_token and time.time() < expires_at - 60) and refresh_token:
            refreshed = _refresh_google_access_token(refresh_token)
            if refreshed and refreshed.get("access_token"):
                access_token = str(refreshed["access_token"])
        if access_token:
            for attempt in range(2):
                try:
                    file_id = _find_backup_file_id(access_token, _backup_filename_for_user(user_id))
                    if file_id:
                        del_req = urllib.request.Request(
                            f"https://www.googleapis.com/drive/v3/files/{file_id}",
                            method="DELETE",
                            headers={"Authorization": f"Bearer {access_token}"},
                        )
                        with urllib.request.urlopen(del_req, timeout=12):
                            pass
                    deleted_remote = True
                    last_error = ""
                    break
                except Exception as exc:
                    last_error = str(exc)
                    logger.warning("delete_drive_backup_for_user attempt %d failed: %s", attempt + 1, exc)
                    if attempt == 0 and refresh_token:
                        refreshed = _refresh_google_access_token(refresh_token)
                        if refreshed and refreshed.get("access_token"):
                            access_token = str(refreshed["access_token"])
        elif had_tokens:
            last_error = "Google Drive access token could not be refreshed."

    _DRIVE_TOK_CACHE.pop(str(user_id), None)
    try:
        save_user_drive_tokens(str(user_id), None)
    except Exception as exc:
        logger.warning("delete_drive_backup_for_user clear DB tokens failed: %s", exc)
    return {
        "ok": deleted_remote or not had_tokens,
        "deleted": deleted_remote,
        "had_tokens": had_tokens,
        "error": last_error,
    }


def delete_drive_backup_for_user(user_id: str, drive_cookie: Optional[str] = None) -> bool:
    """Best-effort delete of the user's XChat backup file from Google Drive and clear stored tokens."""
    return bool(delete_drive_backup_with_status(user_id, drive_cookie).get("deleted"))


def save_drive_backup_for_user(
    uid: str,
    threads: list,
    memory: str = "",
    deleted_ids: Optional[list] = None,
    drive_cookie: Optional[str] = None,
    pending_thread_id: str = "",
    pending_started_at: int = 0,
) -> bool:
    """Upload XChat backup to Google Drive from backend (usable in background tasks)."""
    clean_uid = str(uid or "").strip()
    if not clean_uid:
        return False
    data = None
    if drive_cookie:
        parsed = _verify_local_token(drive_cookie)
        if parsed and str(parsed.get("uid", "")) == clean_uid:
            data = parsed
    if not data:
        cached = _DRIVE_TOK_CACHE.get(clean_uid)
        if cached and time.time() < cached[0] and cached[1]:
            data = cached[1]
        else:
            data = get_user_drive_tokens(clean_uid)
    if not data:
        return False

    access_token = str(data.get("access_token") or "")
    refresh_token = str(data.get("refresh_token") or "")
    expires_at = float(data.get("drive_exp") or 0)
    if not (access_token and time.time() < expires_at - 60):
        if not refresh_token:
            return False
        refreshed = _refresh_google_access_token(refresh_token)
        if not refreshed or not refreshed.get("access_token"):
            return False
        access_token = str(refreshed["access_token"])
        updated_payload = {
            "uid": clean_uid,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "drive_exp": time.time() + int(refreshed.get("expires_in", 3500)),
        }
        try:
            save_user_drive_tokens(clean_uid, updated_payload)
        except Exception:
            pass
        _DRIVE_TOK_CACHE[clean_uid] = (time.time() + _DRIVE_TOK_CACHE_TTL_S, updated_payload)

    now_ms = int(time.time() * 1000)
    deleted_set = {str(x) for x in (deleted_ids or []) if x}
    clean_threads = [
        t for t in (threads or []) if isinstance(t, dict) and str(t.get("id") or "") not in deleted_set
    ][:40]
    content_json = json.dumps(
        {
            "version": 1,
            "ownerUserId": clean_uid,
            "updatedAt": now_ms,
            "pendingThreadId": str(pending_thread_id or ""),
            "pendingStartedAt": int(pending_started_at or 0),
            "threads": clean_threads,
            "memory": str(memory or "")[:1500],
            "deleted_ids": list(deleted_set)[:200],
        },
        ensure_ascii=False,
    )
    backup_name = _backup_filename_for_user(clean_uid)
    try:
        file_id = _find_backup_file_id(access_token, backup_name)
        boundary = f"btechx_{secrets.token_hex(8)}"
        meta = {"name": backup_name}
        if not file_id:
            meta["parents"] = ["appDataFolder"]
        multipart_body = (
            f"--{boundary}\r\n"
            f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(meta)}\r\n"
            f"--{boundary}\r\n"
            f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{content_json}\r\n"
            f"--{boundary}--"
        ).encode("utf-8")
        if file_id:
            upload_url = f"https://www.googleapis.com/upload/drive/v3/files/{file_id}?uploadType=multipart"
            method = "PATCH"
        else:
            upload_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
            method = "POST"
        up_req = urllib.request.Request(
            upload_url,
            data=multipart_body,
            method=method,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
        )
        with urllib.request.urlopen(up_req, timeout=15):
            save_user_xchat_chat_count(clean_uid, len(clean_threads))
            return True
    except Exception as exc:
        logger.warning("save_drive_backup_for_user failed: %s", exc)
        return False


@router.get("/connect")
def connect_drive(
    request: Request,
    response: Response,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        raise HTTPException(status_code=503, detail="Google OAuth is not configured.")

    base_url = _get_public_base_url(request)
    redirect_uri = f"{base_url}/api/auth/google/callback"
    nonce = secrets.token_hex(10)
    state_token = _create_local_token(
        {
            "oauth_nonce": nonce,
            "purpose": "drive_sync",
            "uid": str(user.get("id") or user.get("email") or ""),
        },
        ttl_seconds=600,
    )
    is_https = bool(os.getenv("VERCEL")) or base_url.startswith("https://")
    response.set_cookie(
        key="btechx_oauth_state",
        value=nonce,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=600,
        path="/",
    )
    params = urlencode(
        {
            "client_id": GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": _DRIVE_SCOPE,
            "state": state_token,
            "access_type": "offline",
            "prompt": "select_account consent",
            "include_granted_scopes": "true",
        }
    )
    return {"ok": True, "url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}"}


def handle_drive_oauth_callback(
    request: Request,
    code: str,
    redirect_uri: str,
    uid: str,
) -> RedirectResponse:
    try:
        token_req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=urlencode(
                {
                    "code": code,
                    "client_id": GOOGLE_CLIENT_ID,
                    "client_secret": GOOGLE_CLIENT_SECRET,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                }
            ).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(token_req, timeout=10) as r:
            token_data = json.loads(r.read().decode("utf-8"))
        access_token = str(token_data.get("access_token") or "")
        refresh_token = str(token_data.get("refresh_token") or "")
        if not access_token:
            raise ValueError("Missing Drive access token")
        exp = time.time() + int(token_data.get("expires_in", 3500))
        drive_payload = {
            "uid": uid,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "drive_exp": exp,
        }
        resp = RedirectResponse(url="/xchat.html?drive=connected", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        _set_drive_cookie(resp, request, drive_payload)
        save_user_drive_tokens(uid, drive_payload)
        _DRIVE_TOK_CACHE[str(uid)] = (time.time() + _DRIVE_TOK_CACHE_TTL_S, drive_payload)
        return resp
    except Exception:
        resp = RedirectResponse(url="/xchat.html?drive=error", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp


@router.get("/status")
def drive_status(
    request: Request,
    response: Response,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
    btechx_drive_token: str | None = Cookie(default=None),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    uid = str(user.get("id") or user.get("email") or "")
    now = time.time()
    cached = _DRIVE_TOK_CACHE.get(f"snap:{uid}")
    if cached and now < cached[0] and isinstance(cached[1], tuple):
        db_tok, chat_count = cached[1]
    else:
        db_tok, chat_count = get_user_drive_status_snapshot(uid)
        _DRIVE_TOK_CACHE[f"snap:{uid}"] = (now + _DRIVE_TOK_CACHE_TTL_S, (db_tok, chat_count))
        _DRIVE_TOK_CACHE[uid] = (now + _DRIVE_TOK_CACHE_TTL_S, db_tok)
    tok = _get_valid_drive_token(request, response, btechx_drive_token, uid)
    return {
        "ok": True,
        "connected": bool(tok),
        "chatCount": chat_count,
    }


@router.post("/disconnect")
def disconnect_drive(
    request: Request,
    response: Response,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    is_https = bool(os.getenv("VERCEL")) or request.url.scheme == "https"
    response.delete_cookie(
        key=_DRIVE_COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_https,
    )
    user = verify_access_token(btechx_token, btechx_session, btechx_refresh)
    if user:
        uid = str(user.get("id") or user.get("email") or "")
        save_user_drive_tokens(uid, None)
        now = time.time()
        _DRIVE_TOK_CACHE[uid] = (now + _DRIVE_TOK_CACHE_TTL_S, None)
        _DRIVE_TOK_CACHE.pop(f"snap:{uid}", None)
    return {"ok": True, "connected": False}


@router.get("/restore")
def restore_from_drive(
    request: Request,
    response: Response,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
    btechx_drive_token: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    uid = str(user.get("id") or user.get("email") or "")
    tok = _get_valid_drive_token(request, response, btechx_drive_token, uid)
    if not tok:
        raise HTTPException(status_code=401, detail="Google Drive is not connected.")

    backup_name = _backup_filename_for_user(uid)
    try:
        file_id = _find_backup_file_id(tok, backup_name)
        if not file_id:
            save_user_xchat_chat_count(uid, 0)
            return {"ok": True, "threads": [], "memory": "", "updatedAt": 0, "chatCount": 0, "backupMissing": True}
        dl_req = urllib.request.Request(
            f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media",
            headers={"Authorization": f"Bearer {tok}"},
        )
        with urllib.request.urlopen(dl_req, timeout=15) as r:
            backup = json.loads(r.read().decode("utf-8"))

        epoch = get_user_account_epoch(str(user.get("email") or ""), uid)
        active_uid = str(epoch.get("user_id") or uid)
        owner_id = str(backup.get("ownerUserId") or "").strip()
        backup_updated_ms = int(backup.get("updatedAt") or 0)
        latest_deleted_ms = int(epoch.get("latest_deleted_at_ms") or 0)
        created_at_ms = int(epoch.get("created_at_ms") or 0)

        is_stale_backup = (
            (bool(owner_id) and owner_id != active_uid)
            or (latest_deleted_ms > 0 and backup_updated_ms <= latest_deleted_ms)
            or (not owner_id and created_at_ms > 0 and backup_updated_ms < created_at_ms)
        )
        if is_stale_backup:
            try:
                del_req = urllib.request.Request(
                    f"https://www.googleapis.com/drive/v3/files/{file_id}",
                    method="DELETE",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                with urllib.request.urlopen(del_req, timeout=12):
                    pass
            except Exception:
                pass
            save_user_xchat_chat_count(uid, 0)
            return {"ok": True, "threads": [], "memory": "", "updatedAt": 0, "chatCount": 0, "backupMissing": True}

        restored_threads = backup.get("threads") or []
        save_user_xchat_chat_count(uid, len(restored_threads))
        return {
            "ok": True,
            "backupMissing": False,
            "fileId": file_id,
            "pendingThreadId": str(backup.get("pendingThreadId") or ""),
            "pendingStartedAt": int(backup.get("pendingStartedAt") or 0),
            "threads": restored_threads,
            "chatCount": len(restored_threads),
            "memory": str(backup.get("memory") or ""),
            "updatedAt": backup.get("updatedAt") or 0,
        }
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            response.delete_cookie(key=_DRIVE_COOKIE, path="/")
            raise HTTPException(status_code=401, detail="Google Drive permission expired. Reconnect Drive.")
        raise HTTPException(status_code=502, detail="Could not read backup from Google Drive.")
    except Exception:
        raise HTTPException(status_code=502, detail="Could not read backup from Google Drive.")


@router.post("/sync")
def sync_to_drive(
    body: DriveSyncPayload,
    request: Request,
    response: Response,
    btechx_token: str | None = Cookie(default=None),
    btechx_session: str | None = Cookie(default=None),
    btechx_refresh: str | None = Cookie(default=None),
    btechx_drive_token: str | None = Cookie(default=None),
):
    user = _require_user(btechx_token, btechx_session, btechx_refresh)
    uid = str(user.get("id") or user.get("email") or "")
    limited, _ = is_rate_limited(request, "drive_sync", limit=30, window_s=60, subject=uid)
    if limited:
        raise HTTPException(status_code=429, detail="Syncing too frequently. Please wait.")

    tok = _get_valid_drive_token(request, response, btechx_drive_token, uid)
    if not tok:
        raise HTTPException(status_code=401, detail="Google Drive is not connected.")

    now_ms = int(time.time() * 1000)
    deleted_set = {str(x) for x in (body.deleted_ids or []) if x}
    clean_threads = [t for t in (body.threads or []) if isinstance(t, dict) and str(t.get("id") or "") not in deleted_set][:40]
    content_json = json.dumps(
        {
            "version": 1,
            "ownerUserId": uid,
            "updatedAt": now_ms,
            "threads": clean_threads,
            "memory": body.memory,
            "deleted_ids": list(deleted_set)[:200],
        },
        ensure_ascii=False,
    )

    backup_name = _backup_filename_for_user(uid)
    try:
        file_id = _find_backup_file_id(tok, backup_name)
        boundary = f"btechx_{secrets.token_hex(8)}"
        meta = {"name": backup_name}
        if not file_id:
            meta["parents"] = ["appDataFolder"]

        multipart_body = (
            f"--{boundary}\r\n"
            f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(meta)}\r\n"
            f"--{boundary}\r\n"
            f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{content_json}\r\n"
            f"--{boundary}--"
        ).encode("utf-8")

        if file_id:
            upload_url = f"https://www.googleapis.com/upload/drive/v3/files/{file_id}?uploadType=multipart"
            method = "PATCH"
        else:
            upload_url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
            method = "POST"

        up_req = urllib.request.Request(
            upload_url,
            data=multipart_body,
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
            method=method,
        )
        with urllib.request.urlopen(up_req, timeout=20) as r:
            r.read()
        save_user_xchat_chat_count(uid, len(clean_threads))
        return {"ok": True, "syncedAt": now_ms, "chatCount": len(clean_threads)}
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            response.delete_cookie(key=_DRIVE_COOKIE, path="/")
            raise HTTPException(status_code=401, detail="Google Drive permission expired. Reconnect Drive.")
        raise HTTPException(status_code=502, detail="Could not sync backup to Google Drive.")
    except Exception:
        raise HTTPException(status_code=502, detail="Could not sync backup to Google Drive.")
