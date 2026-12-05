import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Optional
from collections import defaultdict
import urllib.request
import urllib.error
from urllib.parse import quote
from fastapi import APIRouter, BackgroundTasks, Cookie, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.config import (
    BASE_DIR,
    LOCAL_AUTH_SECRET,
    SUPABASE_ANON_KEY,
    SUPABASE_SERVICE_ROLE_KEY,
    SUPABASE_URL,
    is_supabase_configured,
)
from backend.db import (
    archive_deleted_user,
    get_profile_auth_info,
    is_account_deleted_without_active_profile,
    mark_terms_accepted,
    record_auth_activity,
)
from backend.supabase_client import get_supabase_client

router = APIRouter(prefix="/api/auth", tags=["auth"])
_IS_VERCEL = bool(os.getenv("VERCEL"))
LOCAL_USERS_FILE = (
    Path("/tmp/btechx_local_users.json")
    if _IS_VERCEL
    else BASE_DIR / "backend" / ".local_users.json"
)
LOCAL_DELETED_USERS_FILE = (
    Path("/tmp/btechx_deleted_users.json")
    if _IS_VERCEL
    else BASE_DIR / "backend" / ".deleted_users.json"
)
TOKEN_TTL_SECONDS = 365 * 24 * 60 * 60
_RATE_BUCKETS: dict[str, list[float]] = defaultdict(list)
_TOKEN_CACHE: dict[str, tuple[float, dict]] = {}
_TOKEN_CACHE_TTL_S = 60.0


def _check_rate_limit(request: Request, action: str, limit: int = 10, window_s: int = 60) -> None:
    ip = request.client.host if request.client else "unknown"
    key = f"{action}:{ip}"
    now = time.time()
    recent = [t for t in _RATE_BUCKETS[key] if now - t < window_s]
    if len(recent) >= limit:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Please wait a minute and try again.",
        )
    recent.append(now)
    _RATE_BUCKETS[key] = recent


def verify_access_token(
    token: Optional[str],
    session_cookie: Optional[str] = None,
    refresh_cookie: Optional[str] = None,
) -> Optional[dict]:
    if session_cookie:
        session_payload = _verify_local_token(session_cookie)
        if session_payload:
            provider = str(session_payload.get("provider", "email")).lower()
            can_change = bool(session_payload.get("can_change_password", provider != "google"))
            return {
                "id": session_payload.get("id", ""),
                "name": session_payload.get("name", ""),
                "email": session_payload.get("email", ""),
                "year": session_payload.get("year", 1),
                "provider": provider,
                "login_method": session_payload.get("login_method", provider),
                "can_change_password": can_change,
                "password_status": "Password Set" if can_change else "Google Login",
                "sid": session_payload.get("sid", ""),
            }

    if token:
        cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.time()
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and now < cached[0]:
            return cached[1]

        sb = get_supabase_client()
        if sb is not None:
            try:
                res = sb.auth.get_user(token)
                user_obj = getattr(res, "user", None)
                if user_obj:
                    meta = getattr(user_obj, "user_metadata", {}) or {}
                    app_meta = getattr(user_obj, "app_metadata", {}) or {}
                    provider = str(app_meta.get("provider", "email")).lower()
                    uid = getattr(user_obj, "id", "")
                    email_val = getattr(user_obj, "email", "")
                    origin_provider, pw_status = _resolve_account_auth_origin(
                        email_val, uid, default_provider=provider, app_meta=app_meta
                    )
                    can_change = origin_provider == "email"
                    user_dict = {
                        "id": uid,
                        "name": meta.get("name", "") or meta.get("full_name", ""),
                        "email": email_val,
                        "year": meta.get("year", 1),
                        "provider": origin_provider,
                        "login_method": provider,
                        "can_change_password": can_change,
                        "password_status": pw_status,
                    }
                    if len(_TOKEN_CACHE) > 500:
                        _TOKEN_CACHE.clear()
                    _TOKEN_CACHE[cache_key] = (now + _TOKEN_CACHE_TTL_S, user_dict)
                    return user_dict
            except Exception:
                pass
        else:
            payload = _verify_local_token(token)
            if payload:
                return {
                    "id": payload.get("id", ""),
                    "name": payload.get("name", ""),
                    "email": payload.get("email", ""),
                    "year": payload.get("year", 1),
                }

    if refresh_cookie:
        sb = get_supabase_client()
        if sb is not None:
            try:
                res = sb.auth.refresh_session(refresh_cookie)
                user_obj = getattr(res, "user", None)
                if user_obj:
                    meta = getattr(user_obj, "user_metadata", {}) or {}
                    return {
                        "id": getattr(user_obj, "id", ""),
                        "name": meta.get("name", ""),
                        "email": getattr(user_obj, "email", ""),
                        "year": meta.get("year", 1),
                    }
            except Exception:
                pass

    return None


class SignupRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=6, max_length=128)
    year: int = Field(default=1, ge=1, le=4)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=6, max_length=128)


class ResendRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)


class OAuthSessionRequest(BaseModel):
    access_token: str = Field(min_length=10)
    refresh_token: Optional[str] = ""


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=6, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class DeleteAccountRequest(BaseModel):
    confirm_text: str = Field(default="", max_length=20)
    reason: str = Field(default="", max_length=300)


def _normalize_email(email: str) -> str:
    clean = email.strip().lower()
    if "@" not in clean or "." not in clean.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    return clean


def _load_local_users() -> dict:
    if not LOCAL_USERS_FILE.exists():
        return {}
    try:
        return json.loads(LOCAL_USERS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_local_users(users: dict) -> None:
    LOCAL_USERS_FILE.write_text(json.dumps(users, indent=2), encoding="utf-8")


def _is_account_deleted(email: str) -> bool:
    clean_email = email.strip().lower() if email else ""
    if not clean_email:
        return False
    if clean_email in _load_local_users():
        return False
    if is_account_deleted_without_active_profile(clean_email):
        return True
    if LOCAL_DELETED_USERS_FILE.exists():
        try:
            entries = json.loads(LOCAL_DELETED_USERS_FILE.read_text(encoding="utf-8"))
            if isinstance(entries, list) and any(
                str(e.get("email", "")).strip().lower() == clean_email for e in entries
            ):
                return not bool(get_profile_auth_info(clean_email))
        except Exception:
            pass
    return False


def _resolve_account_auth_origin(
    email: str = "",
    user_id: str = "",
    default_provider: str = "email",
    app_meta: Optional[dict] = None,
) -> tuple[str, str]:
    """Determine original signup method ('email' vs 'google'). Deleted accounts start completely fresh."""
    clean_email = email.strip().lower() if email else ""
    prof = get_profile_auth_info(clean_email, user_id)
    if prof:
        if prof.get("auth_provider") == "email" or prof.get("password_status") == "Password Set":
            return "email", "Password Set"

    if clean_email:
        local_rec = _load_local_users().get(clean_email)
        if local_rec:
            if local_rec.get("password_hash") or local_rec.get("provider") == "email":
                return "email", "Password Set"
            if local_rec.get("provider") == "google":
                return "google", "Google Login"

    # If the old account was deleted and has no active profile yet, treat this re-entry as a brand-new user
    if clean_email and not prof and _is_account_deleted(clean_email):
        norm_default = "google" if str(default_provider).lower() == "google" else "email"
        return norm_default, ("Google Login" if norm_default == "google" else "Password Set")

    if app_meta:
        providers = [str(p).lower() for p in (app_meta.get("providers") or [])]
        if "email" in providers or str(app_meta.get("provider", "")).lower() == "email":
            return "email", "Password Set"

    if prof and str(prof.get("auth_provider", "")).lower() == "google":
        return "google", "Google Login"

    norm_default = "google" if str(default_provider).lower() == "google" else "email"
    return norm_default, ("Google Login" if norm_default == "google" else "Password Set")


def _append_local_deleted_user(entry: dict) -> None:
    existing = []
    if LOCAL_DELETED_USERS_FILE.exists():
        try:
            existing = json.loads(LOCAL_DELETED_USERS_FILE.read_text(encoding="utf-8"))
            if not isinstance(existing, list):
                existing = []
        except Exception:
            existing = []
    existing.append(entry)
    LOCAL_DELETED_USERS_FILE.write_text(json.dumps(existing, indent=2), encoding="utf-8")


def _hash_password(password: str, salt: Optional[str] = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=16384,
        r=8,
        p=1,
    )
    return f"{salt_hex}:{dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, expected_hex = stored_hash.split(":", 1)
        computed = _hash_password(password, salt_hex).split(":", 1)[1]
        return hmac.compare_digest(computed, expected_hex)
    except Exception:
        return False


def _create_local_token(user_payload: dict) -> str:
    payload = dict(user_payload)
    if not payload.get("sid"):
        payload["sid"] = secrets.token_hex(12)
    data = {**payload, "exp": int(time.time()) + TOKEN_TTL_SECONDS}
    body = base64.urlsafe_b64encode(json.dumps(data).encode("utf-8")).decode("utf-8")
    sig = hmac.new(
        LOCAL_AUTH_SECRET.encode("utf-8"),
        body.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{body}.{sig}"


def _verify_local_token(token: str) -> Optional[dict]:
    try:
        body, sig = token.split(".", 1)
        expected_sig = hmac.new(
            LOCAL_AUTH_SECRET.encode("utf-8"),
            body.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body.encode("utf-8")).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _safe_auth_error(exc: Exception, fallback: str) -> str:
    """Return only safe user-facing auth messages without leaking internal URLs, keys, or traces."""
    msg = str(exc or "").lower()
    if "already registered" in msg or "already exists" in msg:
        return "An account with this email already exists."
    if "invalid login credentials" in msg or "invalid email or password" in msg:
        return "Invalid email or password."
    if "email not confirmed" in msg:
        return "Please verify your email address before signing in."
    if "password should be at least" in msg or "weak" in msg:
        return "Password does not meet minimum security requirements (6+ characters)."
    if "rate limit" in msg or "too many" in msg:
        return "Too many attempts. Please wait a minute and try again."
    if "expired" in msg or "invalid jwt" in msg or "invalid token" in msg:
        return "Your session has expired. Please sign in again."
    return fallback


def _set_auth_cookie(
    response: Response,
    token: str,
    user_data: Optional[dict] = None,
    refresh_token: Optional[str] = None,
) -> None:
    is_https = bool(os.getenv("VERCEL"))
    if token:
        response.set_cookie(
            key="btechx_token",
            value=token,
            httponly=True,
            secure=is_https,
            samesite="lax",
            max_age=TOKEN_TTL_SECONDS,
            path="/",
        )
    if user_data:
        response.set_cookie(
            key="btechx_session",
            value=_create_local_token(user_data),
            httponly=True,
            secure=is_https,
            samesite="lax",
            max_age=TOKEN_TTL_SECONDS,
            path="/",
        )
    if refresh_token:
        response.set_cookie(
            key="btechx_refresh",
            value=refresh_token,
            httponly=True,
            secure=is_https,
            samesite="lax",
            max_age=TOKEN_TTL_SECONDS,
            path="/",
        )


def _extract_token(
    authorization: Optional[str],
    cookie_token: Optional[str],
) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return cookie_token


@router.post("/signup")
def signup(
    payload: SignupRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
):
    _check_rate_limit(request, "signup")
    email = _normalize_email(payload.email)
    name = payload.name.strip()
    sb = get_supabase_client()

    if sb is not None:
        try:
            res = sb.auth.sign_up(
                {
                    "email": email,
                    "password": payload.password,
                    "options": {"data": {"name": name, "year": payload.year}},
                }
            )
            user_obj = getattr(res, "user", None)
            session_obj = getattr(res, "session", None)
            user_data = {
                "id": getattr(user_obj, "id", ""),
                "name": name,
                "email": email,
                "year": payload.year,
                "provider": "email",
                "password_status": "Password Set",
                "terms_accepted": True,
            }
            ip = request.client.host if request.client else ""
            background_tasks.add_task(
                record_auth_activity,
                user_data["id"],
                email,
                "signup",
                name,
                payload.year,
                ip,
                "email",
                True,
            )
            token = getattr(session_obj, "access_token", "") if session_obj else ""
            refresh_tok = getattr(session_obj, "refresh_token", "") if session_obj else ""
            if token:
                _set_auth_cookie(response, token, user_data, refresh_tok)
                _TOKEN_CACHE[hashlib.sha256(token.encode("utf-8")).hexdigest()] = (
                    time.time() + _TOKEN_CACHE_TTL_S,
                    user_data,
                )
            return {
                "ok": True,
                "mode": "supabase",
                "user": user_data,
                "access_token": token,
                "needs_email_verification": not bool(token),
            }
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=_safe_auth_error(exc, "Could not create account. Please check your details."),
            )

    users = _load_local_users()
    if email in users:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    user_id = secrets.token_hex(8)
    users[email] = {
        "id": user_id,
        "name": name,
        "email": email,
        "year": payload.year,
        "password_hash": _hash_password(payload.password),
        "terms_accepted": True,
        "terms_accepted_at": int(time.time()),
    }
    _save_local_users(users)

    user_data = {"id": user_id, "name": name, "email": email, "year": payload.year}
    token = _create_local_token(user_data)
    _set_auth_cookie(response, token)
    return {
        "ok": True,
        "mode": "local-demo",
        "user": user_data,
        "access_token": token,
        "needs_email_verification": False,
    }


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
):
    _check_rate_limit(request, "login")
    email = _normalize_email(payload.email)

    if _is_account_deleted(email):
        raise HTTPException(
            status_code=403,
            detail="This account was deleted. Please create a new account or sign in with Google to start fresh.",
        )

    origin_provider, _ = _resolve_account_auth_origin(email, default_provider="email")
    if origin_provider == "google":
        raise HTTPException(
            status_code=403,
            detail="This account was created with Google Sign-In. Please log in with Google instead of a password.",
        )

    sb = get_supabase_client()

    if sb is not None:
        try:
            res = sb.auth.sign_in_with_password({"email": email, "password": payload.password})
            user_obj = getattr(res, "user", None)
            session_obj = getattr(res, "session", None)
            meta = getattr(user_obj, "user_metadata", {}) or {}
            user_data = {
                "id": getattr(user_obj, "id", ""),
                "name": meta.get("name", email.split("@")[0]),
                "email": getattr(user_obj, "email", email),
                "year": meta.get("year", 1),
                "provider": "email",
                "login_method": "email",
                "can_change_password": True,
                "password_status": "Password Set",
            }
            token = getattr(session_obj, "access_token", "")
            refresh_tok = getattr(session_obj, "refresh_token", "") if session_obj else ""
            if not token:
                raise HTTPException(status_code=401, detail="Invalid login session.")
            _set_auth_cookie(response, token, user_data, refresh_tok)
            _TOKEN_CACHE[hashlib.sha256(token.encode("utf-8")).hexdigest()] = (
                time.time() + _TOKEN_CACHE_TTL_S,
                user_data,
            )
            ip = request.client.host if request.client else ""
            background_tasks.add_task(
                record_auth_activity,
                user_data["id"],
                user_data["email"],
                "login",
                user_data["name"],
                user_data["year"],
                ip,
                "email",
            )
            return {
                "ok": True,
                "mode": "supabase",
                "user": user_data,
                "access_token": token,
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=401,
                detail=_safe_auth_error(exc, "Invalid email or password."),
            )

    users = _load_local_users()
    record = users.get(email)
    if not record or not _verify_password(payload.password, record.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user_data = {
        "id": record["id"],
        "name": record["name"],
        "email": record["email"],
        "year": record.get("year", 1),
        "provider": "email",
        "login_method": "email",
        "can_change_password": True,
        "password_status": "Password Set",
    }
    token = _create_local_token(user_data)
    _set_auth_cookie(response, token)
    return {
        "ok": True,
        "mode": "local-demo",
        "user": user_data,
        "access_token": token,
    }


@router.get("/me")
def me(
    response: Response,
    authorization: Optional[str] = Header(default=None),
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
):
    token = _extract_token(authorization, btechx_token)
    user_data = verify_access_token(token, btechx_session, btechx_refresh)
    if not user_data:
        raise HTTPException(status_code=401, detail="Session expired or invalid.")

    # Sliding renewal: keep extending the 365-day Session ID on every visit
    _set_auth_cookie(response, token or "", user_data)

    return {
        "ok": True,
        "mode": "supabase" if get_supabase_client() is not None else "local-demo",
        "user": user_data,
    }


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key="btechx_token", path="/")
    response.delete_cookie(key="btechx_session", path="/")
    response.delete_cookie(key="btechx_refresh", path="/")
    return {"ok": True}


@router.post("/resend")
def resend_confirmation(payload: ResendRequest, request: Request):
    _check_rate_limit(request, "resend", limit=5, window_s=60)
    email = _normalize_email(payload.email)
    sb = get_supabase_client()
    if sb is None:
        return {"ok": True, "message": "Email verification is not required in local mode."}
    try:
        sb.auth.resend({"type": "signup", "email": email})
        return {
            "ok": True,
            "message": "Verification email sent. Please check your inbox or spam folder.",
        }
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=_safe_auth_error(exc, "Could not resend verification email."),
        )


@router.get("/google")
def google_oauth_url(request: Request, next: str = ""):
    if not is_supabase_configured():
        raise HTTPException(status_code=503, detail="Google login requires Supabase configuration.")
    base_url = str(request.base_url).rstrip("/")
    redirect_to = f"{base_url}/login.html"
    if next:
        redirect_to += f"?next={quote(next, safe='')}"
    auth_url = f"{SUPABASE_URL.rstrip('/')}/auth/v1/authorize?provider=google&redirect_to={quote(redirect_to, safe='')}"
    return {"ok": True, "url": auth_url}


@router.post("/oauth-session")
def oauth_session(
    payload: OAuthSessionRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
):
    sb = get_supabase_client()
    if sb is None:
        raise HTTPException(status_code=503, detail="Supabase is not configured.")
    try:
        res = sb.auth.get_user(payload.access_token)
        user_obj = getattr(res, "user", None)
        if not user_obj:
            raise HTTPException(status_code=401, detail="Invalid Google session.")
        meta = getattr(user_obj, "user_metadata", {}) or {}
        app_meta = getattr(user_obj, "app_metadata", {}) or {}
        email = getattr(user_obj, "email", "") or ""
        uid = getattr(user_obj, "id", "")
        origin_provider, pw_status = _resolve_account_auth_origin(
            email, uid, default_provider="google", app_meta=app_meta
        )
        prof_info = get_profile_auth_info(email, uid)
        terms_accepted = bool(prof_info.get("terms_accepted")) if prof_info else False
        can_change_pw = origin_provider == "email"
        name = (
            meta.get("full_name")
            or meta.get("name")
            or (email.split("@")[0] if email else "Student")
        )
        user_data = {
            "id": uid,
            "name": name,
            "email": email,
            "year": int(meta.get("year") or 1),
            "provider": origin_provider,
            "login_method": "google",
            "can_change_password": can_change_pw,
            "password_status": pw_status,
            "terms_accepted": terms_accepted,
        }
        _set_auth_cookie(
            response,
            payload.access_token,
            user_data,
            payload.refresh_token or None,
        )
        _TOKEN_CACHE[hashlib.sha256(payload.access_token.encode("utf-8")).hexdigest()] = (
            time.time() + _TOKEN_CACHE_TTL_S,
            user_data,
        )
        ip = request.client.host if request.client else ""
        background_tasks.add_task(
            record_auth_activity,
            user_data["id"],
            email,
            "login",
            name,
            user_data["year"],
            ip,
            origin_provider,
        )
        created_at = getattr(user_obj, "created_at", None)
        last_sign_in = getattr(user_obj, "last_sign_in_at", None)
        is_new_user = False
        if created_at and last_sign_in:
            try:
                is_new_user = abs((last_sign_in - created_at).total_seconds()) <= 20
            except Exception:
                is_new_user = False

        return {
            "ok": True,
            "mode": "supabase",
            "user": user_data,
            "access_token": payload.access_token,
            "is_new_user": is_new_user,
            "terms_accepted": terms_accepted,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=401,
            detail=_safe_auth_error(exc, "Invalid or expired Google session."),
        )


@router.post("/accept-terms")
def accept_terms(
    request: Request,
    response: Response,
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
    authorization: Optional[str] = Header(default=None),
):
    _check_rate_limit(request, "accept_terms", limit=15, window_s=60)
    token = _extract_token(authorization, btechx_token)
    user = verify_access_token(token, btechx_session, btechx_refresh)
    if not user or not user.get("email"):
        raise HTTPException(status_code=401, detail="Authentication required.")

    email = str(user.get("email", "")).strip().lower()
    uid = str(user.get("id", ""))
    name = str(user.get("name", ""))
    year = int(user.get("year") or 1)
    provider = str(user.get("provider", "google")).lower()

    mark_terms_accepted(uid, email, name, year, provider)

    users = _load_local_users()
    if email in users:
        users[email]["terms_accepted"] = True
        users[email]["terms_accepted_at"] = int(time.time())
        _save_local_users(users)

    updated_user = dict(user)
    updated_user["terms_accepted"] = True
    _set_auth_cookie(response, token or "", updated_user)
    if token:
        _TOKEN_CACHE[hashlib.sha256(token.encode("utf-8")).hexdigest()] = (
            time.time() + _TOKEN_CACHE_TTL_S,
            updated_user,
        )
    return {"ok": True, "terms_accepted": True}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
    authorization: Optional[str] = Header(default=None),
):
    _check_rate_limit(request, "change_password", limit=6, window_s=60)
    token = _extract_token(authorization, btechx_token)
    user = verify_access_token(token, btechx_session, btechx_refresh)
    if not user or not user.get("email"):
        raise HTTPException(status_code=401, detail="Authentication required.")

    if not user.get("can_change_password", user.get("provider") != "google"):
        raise HTTPException(
            status_code=400,
            detail="Password change is not applicable for Google Sign-In accounts.",
        )

    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=400,
            detail="New password must be different from your current password.",
        )

    email = user["email"]
    sb = get_supabase_client()
    if sb is not None:
        try:
            res = sb.auth.sign_in_with_password(
                {"email": email, "password": payload.current_password}
            )
            session_obj = getattr(res, "session", None)
            fresh_token = getattr(session_obj, "access_token", "") if session_obj else ""
            if not fresh_token:
                raise HTTPException(status_code=401, detail="Current password is incorrect.")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=401, detail="Current password is incorrect.")

        try:
            req = urllib.request.Request(
                f"{SUPABASE_URL.rstrip('/')}/auth/v1/user",
                data=json.dumps({"password": payload.new_password}).encode("utf-8"),
                method="PUT",
                headers={
                    "Content-Type": "application/json",
                    "apikey": SUPABASE_ANON_KEY,
                    "Authorization": f"Bearer {fresh_token}",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status not in (200, 204):
                    raise HTTPException(status_code=400, detail="Could not update password.")
            return {"ok": True, "message": "Password updated successfully."}
        except urllib.error.HTTPError:
            raise HTTPException(status_code=400, detail="Could not update password. Please verify your current password.")
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=_safe_auth_error(exc, "Could not update password."),
            )

    users = _load_local_users()
    record = users.get(email)
    if not record or not _verify_password(payload.current_password, record.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    record["password_hash"] = _hash_password(payload.new_password)
    _save_local_users(users)
    return {"ok": True, "message": "Password updated successfully."}


@router.post("/delete-account")
def delete_account(
    payload: DeleteAccountRequest,
    request: Request,
    response: Response,
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
    authorization: Optional[str] = Header(default=None),
):
    _check_rate_limit(request, "delete_account", limit=5, window_s=60)
    token = _extract_token(authorization, btechx_token)
    user = verify_access_token(token, btechx_session, btechx_refresh)
    if not user or not user.get("email"):
        raise HTTPException(status_code=401, detail="Authentication required.")

    if payload.confirm_text.strip().upper() != "DELETE":
        raise HTTPException(status_code=400, detail="Please type DELETE to confirm account deletion.")

    email = str(user.get("email", "")).strip().lower()
    user_id = str(user.get("id", ""))
    name = str(user.get("name", ""))
    year = int(user.get("year") or 1)
    provider = str(user.get("provider", "email")).lower()
    pw_status = "Google Login" if provider == "google" else "Password Set"
    reason = payload.reason.strip()

    # 1. Archive into PostgreSQL deleted_users table (if DB configured)
    archive_deleted_user(
        user_id=user_id,
        email=email,
        name=name,
        year=year,
        provider=provider,
        reason=reason,
        snapshot={"user": user},
    )

    # 2. Archive into local deleted_users fallback and remove from active local users
    users = _load_local_users()
    local_record = users.pop(email, None)
    if local_record is not None:
        _save_local_users(users)
    _append_local_deleted_user(
        {
            "original_user_id": user_id,
            "email": email,
            "name": name,
            "year": year,
            "auth_provider": provider,
            "password_status": pw_status,
            "reason": reason,
            "deleted_at": int(time.time()),
            "local_record": local_record or {},
        }
    )

    # 3. Best-effort removal from Supabase Auth active users if service role key is set
    if SUPABASE_SERVICE_ROLE_KEY and SUPABASE_URL and user_id:
        try:
            req = urllib.request.Request(
                f"{SUPABASE_URL.rstrip('/')}/auth/v1/admin/users/{quote(user_id, safe='')}",
                method="DELETE",
                headers={
                    "apikey": SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
                },
            )
            with urllib.request.urlopen(req, timeout=8):
                pass
        except Exception:
            pass

    # 4. Invalidate token cache and clear session cookies
    if token:
        _TOKEN_CACHE.pop(hashlib.sha256(token.encode("utf-8")).hexdigest(), None)
    response.delete_cookie(key="btechx_token", path="/")
    response.delete_cookie(key="btechx_session", path="/")
    response.delete_cookie(key="btechx_refresh", path="/")
    return {
        "ok": True,
        "message": "Your account has been removed from active access and safely archived in Deleted Users.",
    }
