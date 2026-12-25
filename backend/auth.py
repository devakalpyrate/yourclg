import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import ssl
import time
import uuid
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import urllib.request
import urllib.error
from urllib.parse import quote, urlencode
from fastapi import APIRouter, BackgroundTasks, Cookie, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend.config import (
    ALLOW_DEV_OTP,
    ALLOWED_ORIGINS,
    BASE_DIR,
    GMAIL_APP_PASSWORD,
    GMAIL_USER,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    LOCAL_AUTH_SECRET,
    OTP_SECRET,
    SUPABASE_ANON_KEY,
    SUPABASE_SERVICE_ROLE_KEY,
    SUPABASE_URL,
    is_supabase_configured,
)
from backend.core.crypto import encrypt_payload, hash_email
from backend.email_service import (
    build_sign_in_code_email_payload,
    generate_otp_code,
    hash_otp_code,
    is_email_service_configured,
    resolve_email_provider,
    send_sign_in_code_email,
)
from backend.db import (
    archive_deleted_user,
    check_user_exists,
    create_otp_challenge,
    get_profile_auth_info,
    get_user_preferences,
    is_db_configured,
    mark_terms_accepted,
    purge_expired_deleted_users,
    save_user_preferences,
    update_user_profile,
    upsert_user_on_login,
    verify_and_consume_otp_challenge,
)
from backend.rate_limit import check_rate_limit as _check_rate_limit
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
_TOKEN_CACHE: dict[str, tuple[float, dict]] = {}
_TOKEN_CACHE_TTL_S = 60.0
_ME_PROFILE_CACHE: dict[str, tuple[float, Optional[dict], dict]] = {}
_ME_PROFILE_CACHE_TTL_S = 60.0
_USER_EXISTS_CACHE: dict[str, tuple[float, bool]] = {}
_USER_EXISTS_CACHE_TTL_S = 15.0
_LOCAL_OTP_CHALLENGES: dict[str, dict] = {}


def _is_user_active_cached(email_str: str = "", uid_str: str = "") -> bool:
    """Return False only when the DB confirms the user no longer exists (15s cache)."""
    if not is_db_configured():
        return True
    em = (email_str or "").strip().lower()
    uid = (uid_str or "").strip()
    if not em and not uid:
        return True
    key = f"{em}|{uid}"
    now = time.time()
    cached = _USER_EXISTS_CACHE.get(key)
    if cached and now < cached[0]:
        return cached[1]
    exists = check_user_exists(email=em, user_id=uid)
    if exists is None:
        return True  # fail open on transient DB error
    if len(_USER_EXISTS_CACHE) > 500:
        _USER_EXISTS_CACHE.clear()
    _USER_EXISTS_CACHE[key] = (now + _USER_EXISTS_CACHE_TTL_S, bool(exists))
    return bool(exists)


def _invalidate_me_cache(email_str: str = "", uid_str: str = "") -> None:
    em = email_str.strip().lower()
    uid = uid_str.strip()
    for cache in (_ME_PROFILE_CACHE, _USER_EXISTS_CACHE):
        for k in list(cache.keys()):
            k_em, _, k_uid = k.partition("|")
            if (em and k_em == em) or (uid and k_uid == uid):
                cache.pop(k, None)


def _fetch_profile_and_prefs(email_str: str, uid_str: str) -> tuple[Optional[dict], dict]:
    key = f"{email_str.strip().lower()}|{uid_str.strip()}"
    now = time.time()
    cached = _ME_PROFILE_CACHE.get(key)
    if cached and now < cached[0]:
        return cached[1], dict(cached[2])

    with ThreadPoolExecutor(max_workers=2) as pool:
        prof_fut = pool.submit(get_profile_auth_info, email_str, uid_str) if email_str else None
        prefs_fut = pool.submit(get_user_preferences, uid_str) if uid_str else None
        prof = prof_fut.result() if prof_fut else None
        resolved_uid = str((prof or {}).get("id") or uid_str or "")
        if resolved_uid and resolved_uid != uid_str:
            prefs = get_user_preferences(resolved_uid)
        else:
            prefs = prefs_fut.result() if prefs_fut else {}

    _ME_PROFILE_CACHE[key] = (now + _ME_PROFILE_CACHE_TTL_S, prof, dict(prefs or {}))
    return prof, dict(prefs or {})


def verify_access_token(
    token: Optional[str],
    session_cookie: Optional[str] = None,
    refresh_cookie: Optional[str] = None,
) -> Optional[dict]:
    if session_cookie:
        session_payload = _verify_local_token(session_cookie)
        if session_payload:
            em = str(session_payload.get("email", ""))
            uid = str(session_payload.get("id", ""))
            if not _is_user_active_cached(em, uid):
                return None
            provider = str(session_payload.get("provider", "email")).lower()
            can_change = bool(session_payload.get("can_change_password", provider != "google"))
            return {
                "id": session_payload.get("id", ""),
                "name": session_payload.get("name", ""),
                "email": session_payload.get("email", ""),
                "phone": session_payload.get("phone", ""),
                "college_name": session_payload.get("college_name", ""),
                "course": session_payload.get("course", ""),
                "branch": session_payload.get("branch", ""),
                "year": session_payload.get("year"),
                "provider": provider,
                "login_method": session_payload.get("login_method", provider),
                "can_change_password": can_change,
                "password_status": session_payload.get(
                    "password_status",
                    "Password Set" if provider == "email" and can_change else ("Google Login" if provider == "google" else "Email OTP"),
                ),
                "terms_accepted": bool(session_payload.get("terms_accepted", False)),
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
                    prof = get_profile_auth_info(email_val, uid)
                    google_login = bool(prof.get("google_login")) if prof else (provider == "google")
                    origin_provider = "google" if google_login else "otp"
                    pw_status = "Google Login" if google_login else "Email OTP"
                    can_change = False
                    user_dict = {
                        "id": str(prof["id"]) if prof and prof.get("id") else uid,
                        "name": meta.get("name", "") or meta.get("full_name", ""),
                        "email": email_val,
                        "year": int(prof.get("year") or meta.get("year") or 1) if prof else meta.get("year", 1),
                        "provider": origin_provider,
                        "google_login": google_login,
                        "login_method": provider,
                        "can_change_password": can_change,
                        "password_status": pw_status,
                        "terms_accepted": bool(prof.get("terms_accepted", False)) if prof else False,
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
                    "provider": payload.get("provider", "email"),
                    "terms_accepted": bool(payload.get("terms_accepted", False)),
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


class OAuthSessionRequest(BaseModel):
    access_token: str = Field(min_length=10)
    refresh_token: Optional[str] = ""


class OtpSendRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)


class OtpVerifyRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    token: str = Field(min_length=4, max_length=12)
    year: int = Field(default=1, ge=1, le=4)


class PreferencesRequest(BaseModel):
    light_theme: Optional[bool] = None
    minimal_mode: Optional[bool] = None
    selected_year: Optional[int] = Field(default=None, ge=1, le=4)
    public_profile: Optional[bool] = None


class DeleteAccountRequest(BaseModel):
    confirm_text: str = Field(default="", max_length=20)
    reason: str = Field(default="", max_length=300)


class ProfileUpdateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    year: Optional[int] = Field(default=None, ge=1, le=4)
    phone: str = Field(default="", max_length=20)
    college_name: str = Field(default="", max_length=120)
    course: str = Field(default="", max_length=80)
    branch: str = Field(default="", max_length=80)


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



_LAST_PURGE_RUN: float = 0.0
_PURGE_INTERVAL_S = 12 * 3600


def _purge_local_deleted_users(entries: Optional[list] = None) -> tuple[list, int]:
    now = time.time()
    cutoff = now - (7 * 86400)
    if entries is None:
        if not LOCAL_DELETED_USERS_FILE.exists():
            return [], 0
        try:
            entries = json.loads(LOCAL_DELETED_USERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            entries = []
    if not isinstance(entries, list):
        return [], 0
    kept = []
    removed = 0
    for item in entries:
        if not isinstance(item, dict):
            removed += 1
            continue
        purge_at = item.get("purge_at")
        deleted_at = item.get("deleted_at") or 0
        if (purge_at is not None and float(purge_at) <= now) or (purge_at is None and float(deleted_at) <= cutoff):
            removed += 1
        else:
            kept.append(item)
    if removed > 0 and LOCAL_DELETED_USERS_FILE.exists():
        try:
            LOCAL_DELETED_USERS_FILE.write_text(json.dumps(kept, indent=2), encoding="utf-8")
        except Exception:
            pass
    return kept, removed


def _maybe_run_scheduled_purge() -> None:
    global _LAST_PURGE_RUN
    now = time.time()
    if now - _LAST_PURGE_RUN < _PURGE_INTERVAL_S:
        return
    _LAST_PURGE_RUN = now
    try:
        purge_expired_deleted_users()
        _purge_local_deleted_users()
    except Exception:
        pass


def _append_local_deleted_user(entry: dict) -> None:
    existing = []
    if LOCAL_DELETED_USERS_FILE.exists():
        try:
            existing = json.loads(LOCAL_DELETED_USERS_FILE.read_text(encoding="utf-8"))
            if not isinstance(existing, list):
                existing = []
        except Exception:
            existing = []
    existing, _ = _purge_local_deleted_users(existing)
    now = int(time.time())
    safe_entry = {
        "original_user_id": str(entry.get("original_user_id") or ""),
        "email_hash": hash_email(str(entry.get("email") or "")),
        "deleted_at": int(entry.get("deleted_at") or now),
        "purge_at": int(entry.get("deleted_at") or now) + (7 * 86400),
        "encrypted_snapshot": encrypt_payload(entry),
    }
    existing.append(safe_entry)
    LOCAL_DELETED_USERS_FILE.write_text(json.dumps(existing, indent=2), encoding="utf-8")


def _clear_local_deleted_user(email: str) -> None:
    if not email or not LOCAL_DELETED_USERS_FILE.exists():
        return
    try:
        entries = json.loads(LOCAL_DELETED_USERS_FILE.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            return
        target_hash = hash_email(email)
        kept = [
            item for item in entries
            if isinstance(item, dict) and str(item.get("email_hash") or "") != target_hash
        ]
        if len(kept) != len(entries):
            LOCAL_DELETED_USERS_FILE.write_text(json.dumps(kept, indent=2), encoding="utf-8")
    except Exception:
        pass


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


def _create_local_token(user_payload: dict, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    payload = dict(user_payload)
    if not payload.get("sid"):
        payload["sid"] = secrets.token_hex(12)
    data = {**payload, "exp": int(time.time()) + int(ttl_seconds)}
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


def _send_otp_gmail(to_email: str, code: str) -> None:
    """Send a 6-digit OTP email using Gmail SMTP with the dark-card Sign-In Code template."""
    rendered = build_sign_in_code_email_payload(to=to_email, code=code, expires_in_minutes=10)
    msg = MIMEMultipart("alternative")
    msg["Subject"] = rendered["subject"]
    msg["From"] = f"BTechX <{GMAIL_USER}>"
    msg["To"] = to_email
    msg.attach(MIMEText(rendered["text"], "plain"))
    msg.attach(MIMEText(rendered["html"], "html"))

    context = ssl.create_default_context()
    last_err: Optional[Exception] = None
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context, timeout=5) as server:
            server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
            server.sendmail(GMAIL_USER, to_email, msg.as_string())
        return
    except smtplib.SMTPAuthenticationError:
        raise
    except Exception as exc:
        if "535" in str(exc) or "BadCredentials" in str(exc):
            raise
        last_err = exc

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=5) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
            server.sendmail(GMAIL_USER, to_email, msg.as_string())
        return
    except Exception as exc:
        raise exc from last_err


def _hash_otp(email: str, code: str) -> str:
    return hash_otp_code(email, code)


def _create_otp_challenge_cookie(challenge_id: str) -> str:
    return _create_local_token({"cid": challenge_id}, ttl_seconds=600)


def _extract_otp_challenge_id(challenge_cookie: Optional[str]) -> str:
    if not challenge_cookie:
        return ""
    payload = _verify_local_token(challenge_cookie)
    if not payload:
        return ""
    return str(payload.get("cid", "")).strip()


def _verify_local_otp_challenge(challenge_id: str, email: str, expected_hash: str) -> bool:
    entry = _LOCAL_OTP_CHALLENGES.get(challenge_id)
    if not entry:
        return False
    now = time.time()
    if now > entry.get("expires_at", 0) or entry.get("email") != email:
        _LOCAL_OTP_CHALLENGES.pop(challenge_id, None)
        return False
    attempts = int(entry.get("attempts", 0))
    max_attempts = int(entry.get("max_attempts", 5))
    if attempts >= max_attempts:
        _LOCAL_OTP_CHALLENGES.pop(challenge_id, None)
        return False
    if hmac.compare_digest(str(entry.get("otp_hash", "")), expected_hash):
        _LOCAL_OTP_CHALLENGES.pop(challenge_id, None)
        return True
    attempts += 1
    if attempts >= max_attempts:
        _LOCAL_OTP_CHALLENGES.pop(challenge_id, None)
    else:
        entry["attempts"] = attempts
    return False



_OTP_COOLDOWNS: dict[str, float] = {}
_OTP_COOLDOWN_SECONDS = 60


@router.post("/otp/send")
def send_email_otp(payload: OtpSendRequest, request: Request, response: Response):
    _check_rate_limit(request, "otp_send", limit=5, window_s=60)
    email = _normalize_email(payload.email)
    now = time.time()
    cooldown_until = _OTP_COOLDOWNS.get(email, 0.0)
    if now < cooldown_until:
        wait_s = max(1, int(cooldown_until - now + 0.99))
        raise HTTPException(
            status_code=429,
            detail=f"Please wait {wait_s}s before requesting another OTP.",
        )

    if not is_email_service_configured() and not (GMAIL_USER and GMAIL_APP_PASSWORD) and not ALLOW_DEV_OTP:
        raise HTTPException(
            status_code=503,
            detail="Email OTP service is not configured. Please sign in with Google or try again later.",
        )

    code = generate_otp_code(6)
    challenge_id = secrets.token_urlsafe(24)
    otp_hash = _hash_otp(email, code)
    active_provider = resolve_email_provider()
    explicit_console = os.getenv("EMAIL_PROVIDER", "").strip().lower() == "console"

    if active_provider in ("resend", "sendgrid") or (GMAIL_USER and GMAIL_APP_PASSWORD and not explicit_console):
        send_mode = active_provider
        try:
            if active_provider in ("resend", "sendgrid"):
                send_sign_in_code_email(to=email, code=code, expires_in_minutes=10, provider=active_provider)
            else:
                send_mode = "smtp"
                _send_otp_gmail(email, code)
        except smtplib.SMTPAuthenticationError:
            raise HTTPException(
                status_code=502,
                detail="Could not send 6-digit OTP email right now. Please try again.",
            )
        except ValueError as exc:
            raise HTTPException(status_code=500, detail="Email service configuration error.")
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail="Could not send 6-digit OTP email right now. Please try again.",
            )

        stored_db = create_otp_challenge(challenge_id, email, otp_hash, ttl_seconds=600, max_attempts=5)
        if not stored_db:
            if is_db_configured() and _IS_VERCEL:
                raise HTTPException(
                    status_code=503,
                    detail="OTP verification store is temporarily unavailable. Please try again.",
                )
            _LOCAL_OTP_CHALLENGES[challenge_id] = {
                "email": email,
                "otp_hash": otp_hash,
                "attempts": 0,
                "max_attempts": 5,
                "expires_at": time.time() + 600,
            }
        _OTP_COOLDOWNS[email] = time.time() + _OTP_COOLDOWN_SECONDS
        is_https = bool(os.getenv("VERCEL"))
        response.set_cookie(
            key="btechx_otp_challenge",
            value=_create_otp_challenge_cookie(challenge_id),
            httponly=True,
            secure=is_https,
            samesite="lax",
            max_age=600,
            path="/",
        )
        return {
            "ok": True,
            "mode": send_mode,
            "retry_after": _OTP_COOLDOWN_SECONDS,
            "message": f"6-digit OTP sent to {email}. Please check your inbox or spam folder.",
        }

    # Explicit local dev demo mode (requires ALLOW_DEV_OTP=1 and non-Vercel)
    stored_db = create_otp_challenge(challenge_id, email, otp_hash, ttl_seconds=600, max_attempts=5)
    if not stored_db:
        _LOCAL_OTP_CHALLENGES[challenge_id] = {
            "email": email,
            "otp_hash": otp_hash,
            "attempts": 0,
            "max_attempts": 5,
            "expires_at": time.time() + 600,
        }
    _OTP_COOLDOWNS[email] = time.time() + _OTP_COOLDOWN_SECONDS
    is_https = bool(os.getenv("VERCEL"))
    response.set_cookie(
        key="btechx_otp_challenge",
        value=_create_otp_challenge_cookie(challenge_id),
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=600,
        path="/",
    )
    return {
        "ok": True,
        "mode": "local-demo",
        "retry_after": _OTP_COOLDOWN_SECONDS,
        "message": f"Local demo 6-digit OTP generated for {email}: {code}",
        "dev_otp": code,
    }


@router.post("/otp/verify")
def verify_email_otp(
    payload: OtpVerifyRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    btechx_otp_challenge: Optional[str] = Cookie(default=None),
):
    _check_rate_limit(request, "otp_verify", limit=8, window_s=60)
    email = _normalize_email(payload.email)
    code = payload.token.strip()
    if not code:
        raise HTTPException(status_code=400, detail="Please enter the 6-digit verification code.")

    challenge_id = _extract_otp_challenge_id(btechx_otp_challenge)
    if not challenge_id:
        raise HTTPException(status_code=401, detail="Invalid or expired 6-digit OTP code.")

    expected_hash = _hash_otp(email, code)
    db_ok = verify_and_consume_otp_challenge(challenge_id, email, expected_hash)
    if db_ok is None:
        verified = _verify_local_otp_challenge(challenge_id, email, expected_hash)
    else:
        verified = bool(db_ok)
    if not verified:
        raise HTTPException(status_code=401, detail="Invalid or expired 6-digit OTP code.")

    response.delete_cookie(key="btechx_otp_challenge", path="/")

    name = email.split("@")[0] if email else "Student"
    year_val = int(payload.year) if payload.year in (1, 2, 3, 4) else None

    db_user = upsert_user_on_login(email, name, google_login=False, year=year_val)
    _clear_local_deleted_user(email)
    if is_db_configured() and not db_user:
        raise HTTPException(status_code=503, detail="Service temporarily unavailable. Please try again.")
    if db_user:
        _invalidate_me_cache(email, str(db_user.get("id") or ""))
    phone_val = ""
    college_val = ""
    course_val = ""
    branch_val = ""
    if db_user:
        uid = str(db_user["id"])
        name = str(db_user.get("name") or name)
        year_val = int(db_user["year"]) if db_user.get("year") in (1, 2, 3, 4) else None
        phone_val = str(db_user.get("phone") or "")
        college_val = str(db_user.get("college_name") or "")
        course_val = str(db_user.get("course") or "")
        branch_val = str(db_user.get("branch") or "")
        google_login = bool(db_user.get("google_login", False))
        terms_accepted = bool(db_user.get("terms_accepted", False))
    else:
        users = _load_local_users()
        local_rec = users.get(email)
        if local_rec:
            uid = str(local_rec.get("id") or uuid.uuid5(uuid.NAMESPACE_DNS, f"btechx:{email}"))
            name = str(local_rec.get("name") or name)
            year_val = int(local_rec["year"]) if local_rec.get("year") in (1, 2, 3, 4) else None
            phone_val = str(local_rec.get("phone") or "")
            college_val = str(local_rec.get("college_name") or "")
            course_val = str(local_rec.get("course") or "")
            branch_val = str(local_rec.get("branch") or "")
            google_login = bool(local_rec.get("google_login", local_rec.get("provider") == "google"))
            terms_accepted = bool(local_rec.get("terms_accepted", False))
        else:
            uid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"btechx:{email}"))
            google_login = False
            terms_accepted = False
            users[email] = {
                "id": uid,
                "name": name,
                "email": email,
                "year": year_val,
                "phone": "",
                "college_name": "",
                "course": "",
                "branch": "",
                "google_login": google_login,
                "provider": "otp",
                "password_status": "Email OTP",
                "terms_accepted": False,
            }
            try:
                _save_local_users(users)
            except Exception:
                pass

    origin_provider = "google" if google_login else "otp"
    pw_status = "Google Login" if google_login else "Email OTP"

    user_data = {
        "id": uid,
        "name": name,
        "email": email,
        "phone": phone_val,
        "college_name": college_val,
        "course": course_val,
        "branch": branch_val,
        "year": year_val,
        "provider": origin_provider,
        "google_login": google_login,
        "login_method": "otp",
        "can_change_password": False,
        "password_status": pw_status,
        "terms_accepted": terms_accepted,
    }
    token = _create_local_token(user_data)
    _set_auth_cookie(response, token, user_data)
    return {
        "ok": True,
        "mode": resolve_email_provider() if is_email_service_configured() else "local-demo",
        "user": user_data,
        "access_token": "cookie",
        "terms_accepted": terms_accepted,
    }


@router.get("/me")
def me(
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None),
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
):
    _check_rate_limit(request, "auth_me", limit=60, window_s=60)
    token = _extract_token(authorization, btechx_token)
    user_data = verify_access_token(token, btechx_session, btechx_refresh)
    if not user_data:
        raise HTTPException(status_code=401, detail="Session expired or invalid.")

    email_str = str(user_data.get("email", "")).strip().lower()
    uid_str = str(user_data.get("id", ""))
    local_rec = _load_local_users().get(email_str) if email_str else None
    prof, prefs = _fetch_profile_and_prefs(email_str, uid_str)
    if prof:
        if prof.get("id"):
            user_data["id"] = str(prof["id"])
        if prof.get("name"):
            user_data["name"] = str(prof["name"])
        user_data["year"] = int(prof["year"]) if prof.get("year") in (1, 2, 3, 4) else None
        user_data["phone"] = str(prof.get("phone") or user_data.get("phone") or "")
        user_data["college_name"] = str(prof.get("college_name") or user_data.get("college_name") or "")
        user_data["course"] = str(prof.get("course") or user_data.get("course") or "")
        user_data["branch"] = str(prof.get("branch") or user_data.get("branch") or "")
        user_data["terms_accepted"] = bool(prof.get("terms_accepted", False))
    elif is_db_configured():
        if check_user_exists(email_str, uid_str) is False:
            raise HTTPException(status_code=401, detail="Session expired or user not found.")
    elif local_rec:
        user_data["phone"] = str(local_rec.get("phone") or user_data.get("phone") or "")
        user_data["college_name"] = str(local_rec.get("college_name") or user_data.get("college_name") or "")
        user_data["course"] = str(local_rec.get("course") or user_data.get("course") or "")
        user_data["branch"] = str(local_rec.get("branch") or user_data.get("branch") or "")
        if "year" in local_rec:
            user_data["year"] = int(local_rec["year"]) if local_rec.get("year") in (1, 2, 3, 4) else None
        user_data["terms_accepted"] = bool(local_rec.get("terms_accepted", False))

    # Sliding renewal: keep extending the 365-day Session ID on every visit
    _set_auth_cookie(response, token or "", user_data)
    if local_rec and isinstance(local_rec.get("preferences"), dict):
        prefs = {**prefs, **local_rec["preferences"]}

    return {
        "ok": True,
        "mode": "supabase" if is_supabase_configured() else "local-demo",
        "user": user_data,
        "access_token": "cookie",
        "preferences": prefs,
    }


@router.post("/preferences")
def update_preferences(
    payload: PreferencesRequest,
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None),
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
):
    _check_rate_limit(request, "preferences", limit=30, window_s=60)
    token = _extract_token(authorization, btechx_token)
    user_data = verify_access_token(token, btechx_session, btechx_refresh)
    if not user_data or not user_data.get("email"):
        raise HTTPException(status_code=401, detail="Authentication required.")

    uid = str(user_data.get("id", ""))
    email = str(user_data.get("email", "")).strip().lower()
    current = get_user_preferences(uid)
    users = _load_local_users()
    if email in users and isinstance(users[email].get("preferences"), dict):
        current = {**current, **users[email]["preferences"]}

    updated = {
        "light_theme": bool(payload.light_theme) if payload.light_theme is not None else bool(current.get("light_theme", False)),
        "minimal_mode": bool(payload.minimal_mode) if payload.minimal_mode is not None else bool(current.get("minimal_mode", False)),
        "selected_year": int(payload.selected_year) if payload.selected_year is not None else int(current.get("selected_year") or user_data.get("year") or 1),
        "public_profile": bool(payload.public_profile) if payload.public_profile is not None else bool(current.get("public_profile", False)),
    }

    if (
        updated["light_theme"] == bool(current.get("light_theme", False))
        and updated["minimal_mode"] == bool(current.get("minimal_mode", False))
        and updated["selected_year"] == int(current.get("selected_year") or user_data.get("year") or 1)
        and updated["public_profile"] == bool(current.get("public_profile", False))
    ):
        return {"ok": True, "preferences": updated, "unchanged": True}

    saved_db = save_user_preferences(uid, updated)
    if is_db_configured() and not saved_db:
        raise HTTPException(
            status_code=503,
            detail="Could not save preferences right now. Please try again.",
        )
    _invalidate_me_cache(email, uid)
    if email in users:
        users[email]["preferences"] = updated
        users[email]["year"] = updated["selected_year"]
        try:
            _save_local_users(users)
        except Exception:
            pass

    refreshed_user = dict(user_data)
    refreshed_user["year"] = updated["selected_year"]
    _set_auth_cookie(response, token or "", refreshed_user)
    return {"ok": True, "preferences": updated}


@router.post("/profile")
def update_profile(
    payload: ProfileUpdateRequest,
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None),
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
):
    _check_rate_limit(request, "profile_update", limit=15, window_s=60)
    token = _extract_token(authorization, btechx_token)
    user_data = verify_access_token(token, btechx_session, btechx_refresh)
    if not user_data or not user_data.get("email"):
        raise HTTPException(status_code=401, detail="Authentication required.")

    clean_name = payload.name.strip()[:80]
    if not clean_name:
        raise HTTPException(status_code=400, detail="Full name cannot be empty.")

    clean_phone = payload.phone.strip()[:20]
    if clean_phone and not re.fullmatch(r"[0-9+\-\s()]{7,20}", clean_phone):
        raise HTTPException(status_code=400, detail="Please enter a valid phone number.")

    clean_college = payload.college_name.strip()[:120]
    clean_course = payload.course.strip()[:80]
    clean_branch = payload.branch.strip()[:80]
    clean_year = max(1, min(4, int(payload.year))) if payload.year in (1, 2, 3, 4) else None
    uid = str(user_data.get("id", ""))
    email = str(user_data.get("email", "")).strip().lower()

    db_row = update_user_profile(
        user_id=uid,
        email=email,
        name=clean_name,
        year=clean_year,
        phone=clean_phone,
        college_name=clean_college,
        course=clean_course,
        branch=clean_branch,
    )

    if not is_db_configured():
        users = _load_local_users()
        if email not in users:
            users[email] = {
                "id": uid,
                "name": clean_name,
                "email": email,
                "year": clean_year,
                "google_login": bool(user_data.get("google_login", False)),
                "provider": user_data.get("provider", "google"),
                "terms_accepted": bool(user_data.get("terms_accepted", False)),
            }
        users[email]["name"] = clean_name
        users[email]["year"] = clean_year
        users[email]["phone"] = clean_phone
        users[email]["college_name"] = clean_college
        users[email]["course"] = clean_course
        users[email]["branch"] = clean_branch
        try:
            _save_local_users(users)
        except Exception:
            pass

    if clean_year is not None:
        current_prefs = get_user_preferences(uid)
        current_prefs["selected_year"] = clean_year
        save_user_preferences(uid, current_prefs)
    _invalidate_me_cache(email, uid)

    updated_user = dict(user_data)
    updated_user["name"] = (db_row or {}).get("name") or clean_name
    raw_yr = (db_row or {}).get("year") if db_row is not None else clean_year
    updated_user["year"] = int(raw_yr) if raw_yr in (1, 2, 3, 4) else None
    updated_user["phone"] = (db_row or {}).get("phone") if db_row is not None else clean_phone
    updated_user["college_name"] = (db_row or {}).get("college_name") if db_row is not None else clean_college
    updated_user["course"] = (db_row or {}).get("course") if db_row is not None else clean_course
    updated_user["branch"] = (db_row or {}).get("branch") if db_row is not None else clean_branch
    new_session_token = _create_local_token(updated_user)
    _set_auth_cookie(response, token or new_session_token, updated_user)
    if token:
        _TOKEN_CACHE[hashlib.sha256(token.encode("utf-8")).hexdigest()] = (
            time.time() + _TOKEN_CACHE_TTL_S,
            updated_user,
        )
    return {
        "ok": True,
        "db_saved": db_row is not None,
        "user": updated_user,
        "message": "Profile updated successfully.",
    }


@router.post("/logout")
def logout(request: Request, response: Response):
    _check_rate_limit(request, "auth_logout", limit=20, window_s=60)
    response.delete_cookie(key="btechx_token", path="/")
    response.delete_cookie(key="btechx_session", path="/")
    response.delete_cookie(key="btechx_refresh", path="/")
    return {"ok": True}


def _get_public_base_url(request: Request) -> str:
    allowed_hosts = set()
    for origin in ALLOWED_ORIGINS:
        clean = origin.replace("https://", "").replace("http://", "").split("/")[0].strip().lower()
        if clean:
            allowed_hosts.add(clean)
    if request.url.netloc:
        allowed_hosts.add(request.url.netloc.lower())
    xf_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    xf_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if xf_host and xf_host.lower() in allowed_hosts:
        proto = xf_proto if xf_proto in ("http", "https") else ("https" if os.getenv("VERCEL") else request.url.scheme)
        return f"{proto}://{xf_host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _sanitize_next_target(raw_next: str) -> str:
    n = (raw_next or "").strip()
    if n and not n.startswith("/") and "//" not in n and "\\" not in n and re.fullmatch(r"[a-zA-Z0-9_.\-/?=&]+", n):
        return n
    return ""


def _get_google_redirect_uri(request: Request) -> str:
    pinned = (os.getenv("GOOGLE_REDIRECT_URI") or "").strip()
    if pinned:
        return pinned
    pub_base = (os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if pub_base:
        return f"{pub_base}/api/auth/google/callback"
    base_url = _get_public_base_url(request)
    return f"{base_url}/api/auth/google/callback"


@router.get("/google")
def google_oauth_url(request: Request, response: Response, next: str = "", app: int = 0):
    _check_rate_limit(request, "google_oauth", limit=20, window_s=60)
    if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
        base_url = _get_public_base_url(request)
        redirect_uri = _get_google_redirect_uri(request)
        safe_next = _sanitize_next_target(next)
        nonce = secrets.token_hex(10)
        state_token = _create_local_token(
            {"oauth_nonce": nonce, "next": safe_next, "app": bool(app)},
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
                "scope": "openid email profile https://www.googleapis.com/auth/drive.appdata",
                "state": state_token,
                "prompt": "select_account consent",
                "access_type": "offline",
                "include_granted_scopes": "true",
            }
        )
        return {"ok": True, "url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}"}

    if not is_supabase_configured():
        raise HTTPException(status_code=503, detail="Google login is not configured.")
    base_url = _get_public_base_url(request)
    redirect_to = f"{base_url}/login.html"
    if next:
        redirect_to += f"?next={quote(next, safe='')}"
    auth_url = f"{SUPABASE_URL.rstrip('/')}/auth/v1/authorize?provider=google&redirect_to={quote(redirect_to, safe='')}"
    return {"ok": True, "url": auth_url}


@router.get("/google/callback")
def google_oauth_callback(
    request: Request,
    background_tasks: BackgroundTasks,
    code: str = "",
    state: str = "",
    error: str = "",
    btechx_oauth_state: Optional[str] = Cookie(default=None),
):
    _check_rate_limit(request, "google_callback", limit=20, window_s=60)
    if error or not code or not state:
        resp = RedirectResponse(url="/login.html?google_error=1", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

    state_payload = _verify_local_token(state)
    is_app_flow = bool(state_payload and state_payload.get("app"))
    if not state_payload or (
        not is_app_flow
        and (
            not btechx_oauth_state
            or not hmac.compare_digest(
                str(state_payload.get("oauth_nonce", "")), str(btechx_oauth_state)
            )
        )
    ):
        resp = RedirectResponse(url="/login.html?google_error=1", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

    safe_next = _sanitize_next_target(str(state_payload.get("next", "")))
    redirect_uri = _get_google_redirect_uri(request)

    if state_payload.get("purpose") == "drive_sync":
        from backend.drive_sync import handle_drive_oauth_callback

        return handle_drive_oauth_callback(
            request=request,
            code=code,
            redirect_uri=redirect_uri,
            uid=str(state_payload.get("uid", "")),
        )

    if state_payload.get("purpose") == "owner_papers_drive" and not _IS_VERCEL:
        try:
            tok_req = urllib.request.Request(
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
            with urllib.request.urlopen(tok_req, timeout=8) as tr:
                tdata = json.loads(tr.read().decode("utf-8"))
            rtok = str(tdata.get("refresh_token") or "").strip()
            if rtok:
                env_path = BASE_DIR / ".env"
                existing_env = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
                lines = [ln for ln in existing_env.splitlines() if not ln.startswith("OWNER_DRIVE_REFRESH_TOKEN=")]
                lines.append(f"OWNER_DRIVE_REFRESH_TOKEN={rtok}")
                env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                os.environ["OWNER_DRIVE_REFRESH_TOKEN"] = rtok
                resp = RedirectResponse(url="/articles.html?owner_drive=connected#r-paper", status_code=302)
            else:
                resp = RedirectResponse(url="/articles.html?owner_drive=no_refresh_token#r-paper", status_code=302)
        except Exception:
            resp = RedirectResponse(url="/articles.html?owner_drive=error#r-paper", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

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
        with urllib.request.urlopen(token_req, timeout=8) as token_resp:
            token_data = json.loads(token_resp.read().decode("utf-8"))
        google_access = token_data.get("access_token", "")
        google_refresh = str(token_data.get("refresh_token") or "")
        google_expires_in = int(token_data.get("expires_in") or 3500)
        google_scope = str(token_data.get("scope") or "")
        if not google_access:
            raise ValueError("Missing access token")

        info_req = urllib.request.Request(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {google_access}"},
        )
        with urllib.request.urlopen(info_req, timeout=8) as info_resp:
            g_user = json.loads(info_resp.read().decode("utf-8"))
    except Exception:
        resp = RedirectResponse(url="/login.html?google_error=1", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

    email = str(g_user.get("email", "")).strip().lower()
    if not email:
        resp = RedirectResponse(url="/login.html?google_error=1", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

    name = str(g_user.get("name") or email.split("@")[0] or "Student").strip()[:80]
    db_user = upsert_user_on_login(email, name, google_login=True, year=None)
    _clear_local_deleted_user(email)
    if is_db_configured() and not db_user:
        resp = RedirectResponse(url="/login.html?google_error=1", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp
    if db_user:
        _invalidate_me_cache(email, str(db_user.get("id") or ""))
    phone_val = ""
    college_val = ""
    course_val = ""
    branch_val = ""
    if db_user:
        uid = str(db_user["id"])
        name = str(db_user.get("name") or name)
        year_val = int(db_user["year"]) if db_user.get("year") in (1, 2, 3, 4) else None
        phone_val = str(db_user.get("phone") or "")
        college_val = str(db_user.get("college_name") or "")
        course_val = str(db_user.get("course") or "")
        branch_val = str(db_user.get("branch") or "")
        google_login = bool(db_user.get("google_login", True))
        terms_accepted = bool(db_user.get("terms_accepted", False))
    else:
        users = _load_local_users()
        local_rec = users.get(email)
        if local_rec:
            uid = str(local_rec.get("id") or uuid.uuid5(uuid.NAMESPACE_DNS, f"btechx:{email}"))
            name = str(local_rec.get("name") or name)
            year_val = int(local_rec["year"]) if local_rec.get("year") in (1, 2, 3, 4) else None
            phone_val = str(local_rec.get("phone") or "")
            college_val = str(local_rec.get("college_name") or "")
            course_val = str(local_rec.get("course") or "")
            branch_val = str(local_rec.get("branch") or "")
            google_login = bool(local_rec.get("google_login", local_rec.get("provider") == "google"))
            terms_accepted = bool(local_rec.get("terms_accepted", False))
        else:
            uid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"btechx:{email}"))
            year_val = None
            google_login = True
            terms_accepted = False
            users[email] = {
                "id": uid,
                "name": name,
                "email": email,
                "year": None,
                "phone": "",
                "college_name": "",
                "course": "",
                "branch": "",
                "google_login": google_login,
                "provider": "google",
                "terms_accepted": False,
            }
            try:
                _save_local_users(users)
            except Exception:
                pass

    origin_provider = "google" if google_login else "otp"

    user_data = {
        "id": uid,
        "name": name,
        "email": email,
        "phone": phone_val,
        "college_name": college_val,
        "course": course_val,
        "branch": branch_val,
        "year": year_val,
        "provider": origin_provider,
        "google_login": google_login,
        "login_method": "google",
        "terms_accepted": terms_accepted,
    }
    session_token = _create_local_token(user_data)
    if is_app_flow:
        if "drive" in google_scope:
            try:
                from backend.drive_sync import store_drive_tokens_for_user

                store_drive_tokens_for_user(request, None, uid, google_access, google_refresh, google_expires_in)
            except Exception:
                pass
        deep_url = f"btechx://auth?token={quote(session_token, safe='')}"
        if safe_next:
            deep_url += f"&next={quote(safe_next, safe='')}"
        safe_deep_json = json.dumps(deep_url)
        safe_deep_attr = deep_url.replace("&", "&amp;").replace('"', "&quot;")
        html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Returning to BTechX...</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0a0a0d;color:#f4f4f6;font-family:system-ui,sans-serif;text-align:center;padding:24px}}a{{display:inline-block;margin-top:16px;padding:12px 22px;border-radius:10px;background:#fff;color:#0a0a0d;font-weight:600;text-decoration:none}}</style>
</head><body><div><h2>Sign in successful</h2><p>Returning to BTechX app...</p><a href="{safe_deep_attr}">Open BTechX App</a></div>
<script>window.location.replace({safe_deep_json});</script></body></html>"""
        resp = HTMLResponse(content=html)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

    target_url = "/login.html?google_done=1"
    if safe_next:
        target_url += f"&next={quote(safe_next, safe='')}"

    resp = RedirectResponse(url=target_url, status_code=302)
    resp.delete_cookie(key="btechx_oauth_state", path="/")
    _set_auth_cookie(resp, session_token, user_data)
    if "drive" in google_scope:
        try:
            from backend.drive_sync import store_drive_tokens_for_user

            store_drive_tokens_for_user(request, resp, uid, google_access, google_refresh, google_expires_in)
        except Exception:
            pass
    _TOKEN_CACHE[hashlib.sha256(session_token.encode("utf-8")).hexdigest()] = (
        time.time() + _TOKEN_CACHE_TTL_S,
        user_data,
    )
    return resp


@router.get("/app-session")
def app_session_exchange(token: str, request: Request, response: Response):
    _check_rate_limit(request, "app_session", limit=20, window_s=60)
    user_data = _verify_local_token(token)
    if not user_data or not user_data.get("email"):
        raise HTTPException(status_code=401, detail="Invalid or expired app login token.")
    _set_auth_cookie(response, token, user_data)
    _TOKEN_CACHE[hashlib.sha256(token.encode("utf-8")).hexdigest()] = (
        time.time() + _TOKEN_CACHE_TTL_S,
        user_data,
    )
    return {"ok": True, "access_token": token, "user": user_data}


@router.post("/oauth-session")
def oauth_session(
    payload: OAuthSessionRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
):
    _check_rate_limit(request, "oauth_session", limit=15, window_s=60)
    sb = get_supabase_client()
    if sb is None:
        raise HTTPException(status_code=503, detail="Authentication service is temporarily unavailable.")
    try:
        res = sb.auth.get_user(payload.access_token)
        user_obj = getattr(res, "user", None)
        if not user_obj:
            raise HTTPException(status_code=401, detail="Invalid Google session.")
        meta = getattr(user_obj, "user_metadata", {}) or {}
        email = getattr(user_obj, "email", "") or ""
        uid = getattr(user_obj, "id", "")
        name = (
            meta.get("full_name")
            or meta.get("name")
            or (email.split("@")[0] if email else "Student")
        )
        year_val = int(meta.get("year") or 1)
        db_user = upsert_user_on_login(email, name, google_login=True, year=year_val)
        _clear_local_deleted_user(email)
        google_login = bool(db_user.get("google_login", True)) if db_user else True
        origin_provider = "google" if google_login else "otp"
        pw_status = "Google Login" if google_login else "Email OTP"
        terms_accepted = bool(db_user.get("terms_accepted")) if db_user else False
        user_data = {
            "id": str(db_user["id"]) if db_user and db_user.get("id") else uid,
            "name": str(db_user.get("name") or name) if db_user else name,
            "email": email,
            "year": int(db_user.get("year") or year_val) if db_user else year_val,
            "provider": origin_provider,
            "google_login": google_login,
            "login_method": "google",
            "can_change_password": False,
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
            "access_token": "cookie",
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
    btechx_drive_token: Optional[str] = Cookie(default=None),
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

    db_saved = mark_terms_accepted(uid, email, name, year, google_login=(provider == "google"))
    _invalidate_me_cache(email, uid)

    users = _load_local_users()
    if email not in users:
        users[email] = {
            "id": uid,
            "name": name,
            "email": email,
            "year": year,
            "google_login": provider == "google",
            "provider": provider,
        }
    users[email]["terms_accepted"] = True
    users[email]["terms_accepted_at"] = int(time.time())
    try:
        _save_local_users(users)
    except Exception:
        pass

    updated_user = dict(user)
    updated_user["terms_accepted"] = True
    new_session_token = _create_local_token(updated_user)
    _set_auth_cookie(response, token or new_session_token, updated_user)
    if token:
        _TOKEN_CACHE[hashlib.sha256(token.encode("utf-8")).hexdigest()] = (
            time.time() + _TOKEN_CACHE_TTL_S,
            updated_user,
        )
    return {
        "ok": True,
        "terms_accepted": True,
        "db_saved": db_saved,
        "user": updated_user,
        "access_token": "cookie",
    }


@router.post("/delete-account")
def delete_account(
    payload: DeleteAccountRequest,
    request: Request,
    response: Response,
    btechx_token: Optional[str] = Cookie(default=None),
    btechx_session: Optional[str] = Cookie(default=None),
    btechx_refresh: Optional[str] = Cookie(default=None),
    btechx_drive_token: Optional[str] = Cookie(default=None),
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
    provider = str(user.get("provider", "otp")).lower()
    google_login = bool(user.get("google_login")) if "google_login" in user else (provider == "google")
    pw_status = "Google Login" if google_login else "Email OTP"
    reason = payload.reason.strip()

    # 0. Delete user's XChat backup from Google Drive and clear Drive tokens
    drive_res = {"ok": True, "deleted": False, "had_tokens": False, "error": ""}
    try:
        from backend.drive_sync import delete_drive_backup_with_status

        drive_res = delete_drive_backup_with_status(user_id, btechx_drive_token)
    except Exception as exc:
        drive_res = {"ok": False, "deleted": False, "had_tokens": bool(btechx_drive_token), "error": str(exc)}
    response.delete_cookie(key="btechx_drive_token", path="/")

    drive_warning = ""
    if drive_res.get("had_tokens") and not drive_res.get("ok"):
        drive_warning = (
            "Your account was deleted, but we could not automatically remove your hidden XChat backup "
            "from Google Drive. Please open Google Drive -> Settings -> Manage Apps -> BTechX -> "
            "Options -> Delete hidden app data."
        )

    # 1. Permanently delete XChat/user from active DB and archive into deleted_users for 7 days
    archive_deleted_user(
        user_id=user_id,
        email=email,
        name=name,
        year=year,
        google_login=google_login,
        reason=reason,
        snapshot={"user": user},
    )
    _invalidate_me_cache(email, user_id)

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
        "drive_backup_deleted": bool(drive_res.get("deleted") or not drive_res.get("had_tokens")),
        "drive_cleanup_warning": drive_warning,
        "message": "Account deleted successfully.",
    }


@router.get("/internal/purge-deleted")
def cron_purge_deleted_users(authorization: Optional[str] = Header(default=None)):
    """Daily scheduled job (Vercel Cron) to purge expired 30-day deletion records."""
    cron_secret = os.getenv("CRON_SECRET", "").strip() or LOCAL_AUTH_SECRET
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token or not hmac.compare_digest(token, cron_secret):
        raise HTTPException(status_code=401, detail="Unauthorized.")
    db_purged = purge_expired_deleted_users()
    _, local_purged = _purge_local_deleted_users()
    return {"ok": True, "db_purged": db_purged, "local_purged": local_purged}
