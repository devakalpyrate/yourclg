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
import urllib.request
import urllib.error
from urllib.parse import quote, urlencode
from fastapi import APIRouter, BackgroundTasks, Cookie, Header, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from backend.config import (
    BASE_DIR,
    GMAIL_APP_PASSWORD,
    GMAIL_USER,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    LOCAL_AUTH_SECRET,
    SUPABASE_ANON_KEY,
    SUPABASE_SERVICE_ROLE_KEY,
    SUPABASE_URL,
    is_supabase_configured,
)
from backend.db import (
    archive_deleted_user,
    get_auth_user_id_by_email,
    get_profile_auth_info,
    get_user_preferences,
    is_account_deleted_without_active_profile,
    mark_terms_accepted,
    record_auth_activity,
    save_user_preferences,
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
_LOCAL_OTPS: dict[str, tuple[str, float]] = {}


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
    """Send a 6-digit OTP email using Gmail SMTP."""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"{code} is your BTechX verification code"
    msg["From"] = f"BTechX <{GMAIL_USER}>"
    msg["To"] = to_email

    text_body = (
        f"Your BTechX verification code is: {code}\n\n"
        "This code expires in 10 minutes. If you did not request this, you can safely ignore this email."
    )
    html_body = (
        '<div style="font-family:Inter,Arial,sans-serif;max-width:460px;margin:0 auto;padding:24px;'
        'background:#0c0c0e;color:#ffffff;border-radius:12px;border:1px solid #27272a;">'
        '<h2 style="margin:0 0 10px;font-size:20px;">BTechX Sign-In Code</h2>'
        '<p style="margin:0 0 18px;color:#a1a1aa;font-size:14px;">Enter this 6-digit code to finish signing in:</p>'
        f'<div style="font-size:30px;font-weight:800;letter-spacing:6px;padding:14px 18px;background:#18181b;'
        f'border-radius:10px;text-align:center;color:#ffffff;">{code}</div>'
        '<p style="margin:18px 0 0;color:#71717a;font-size:12px;">Valid for 10 minutes. Never share this code with anyone.</p>'
        "</div>"
    )
    msg.attach(MIMEText(text_body, "plain"))
    msg.attach(MIMEText(html_body, "html"))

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


def _create_otp_challenge_token(email: str, code: str) -> str:
    return _create_local_token(
        {"otp_email": email, "otp_hash": hashlib.sha256(f"{email}:{code}".encode("utf-8")).hexdigest()},
        ttl_seconds=600,
    )


def _verify_otp_challenge_token(challenge_cookie: Optional[str], email: str, code: str) -> bool:
    if not challenge_cookie:
        return False
    payload = _verify_local_token(challenge_cookie)
    if not payload or payload.get("otp_email") != email:
        return False
    expected = hashlib.sha256(f"{email}:{code}".encode("utf-8")).hexdigest()
    return hmac.compare_digest(str(payload.get("otp_hash", "")), expected)


def _ensure_supabase_and_record(
    uid: str,
    email: str,
    name: str,
    year_val: int,
    ip: str,
    provider: str,
) -> None:
    if SUPABASE_SERVICE_ROLE_KEY and SUPABASE_URL:
        try:
            req = urllib.request.Request(
                f"{SUPABASE_URL.rstrip('/')}/auth/v1/admin/users",
                data=json.dumps(
                    {
                        "id": uid,
                        "email": email,
                        "email_confirm": True,
                        "user_metadata": {"name": name, "year": year_val},
                    }
                ).encode("utf-8"),
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "apikey": SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
                },
            )
            with urllib.request.urlopen(req, timeout=6):
                pass
        except Exception:
            pass
    record_auth_activity(uid, email, "login", name, year_val, ip, provider)


@router.post("/otp/send")
def send_email_otp(payload: OtpSendRequest, request: Request, response: Response):
    _check_rate_limit(request, "otp_send", limit=5, window_s=60)
    email = _normalize_email(payload.email)
    code = f"{secrets.randbelow(1000000):06d}"

    if GMAIL_USER and GMAIL_APP_PASSWORD:
        try:
            _send_otp_gmail(email, code)
        except smtplib.SMTPAuthenticationError:
            raise HTTPException(
                status_code=502,
                detail="Gmail SMTP login failed (invalid App Password). Please update GMAIL_APP_PASSWORD in .env.",
            )
        except Exception as exc:
            if "535" in str(exc) or "BadCredentials" in str(exc):
                raise HTTPException(
                    status_code=502,
                    detail="Gmail SMTP login failed (invalid App Password). Please update GMAIL_APP_PASSWORD in .env.",
                )
            raise HTTPException(
                status_code=502,
                detail="Could not send 6-digit OTP email right now. Please try again.",
            )

        _LOCAL_OTPS[email] = (code, time.time() + 600)
        is_https = bool(os.getenv("VERCEL"))
        response.set_cookie(
            key="btechx_otp_challenge",
            value=_create_otp_challenge_token(email, code),
            httponly=True,
            secure=is_https,
            samesite="lax",
            max_age=600,
            path="/",
        )
        return {
            "ok": True,
            "mode": "smtp",
            "message": f"6-digit OTP sent to {email}. Please check your inbox or spam folder.",
        }

    # Local dev fallback when GMAIL_USER / GMAIL_APP_PASSWORD are not set
    _LOCAL_OTPS[email] = (code, time.time() + 600)
    is_https = bool(os.getenv("VERCEL"))
    response.set_cookie(
        key="btechx_otp_challenge",
        value=_create_otp_challenge_token(email, code),
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=600,
        path="/",
    )
    return {
        "ok": True,
        "mode": "local-demo",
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

    entry = _LOCAL_OTPS.get(email)
    mem_ok = bool(entry and time.time() <= entry[1] and hmac.compare_digest(entry[0], code))
    cookie_ok = _verify_otp_challenge_token(btechx_otp_challenge, email, code)
    if not (mem_ok or cookie_ok):
        raise HTTPException(status_code=401, detail="Invalid or expired 6-digit OTP code.")

    _LOCAL_OTPS.pop(email, None)
    response.delete_cookie(key="btechx_otp_challenge", path="/")

    prof_info = get_profile_auth_info(email)
    has_profile = bool(prof_info and prof_info.get("id"))
    uid = (
        prof_info["id"]
        if has_profile
        else (get_auth_user_id_by_email(email) or str(uuid.uuid5(uuid.NAMESPACE_DNS, f"btechx:{email}")))
    )
    name = email.split("@")[0] if email else "Student"
    year_val = int(payload.year or 1)

    terms_accepted = bool(prof_info.get("terms_accepted")) if prof_info else False
    origin_provider = (
        str(prof_info.get("auth_provider", "otp")).lower()
        if prof_info and prof_info.get("auth_provider") == "email"
        else "otp"
    )
    can_change_pw = origin_provider == "email"
    pw_status = "Password Set" if can_change_pw else "Email OTP"

    # Also sync local user record when running without PostgreSQL
    users = _load_local_users()
    local_rec = users.get(email)
    if local_rec and not prof_info:
        terms_accepted = bool(local_rec.get("terms_accepted", False))
        uid = local_rec.get("id") or uid
        name = local_rec.get("name") or name
    elif not prof_info and not local_rec:
        users[email] = {
            "id": uid,
            "name": name,
            "email": email,
            "year": year_val,
            "provider": origin_provider,
            "password_status": pw_status,
            "terms_accepted": False,
        }
        try:
            _save_local_users(users)
        except Exception:
            pass

    user_data = {
        "id": uid,
        "name": name,
        "email": email,
        "year": year_val,
        "provider": origin_provider,
        "login_method": "otp",
        "can_change_password": can_change_pw,
        "password_status": pw_status,
        "terms_accepted": terms_accepted,
    }
    token = _create_local_token(user_data)
    _set_auth_cookie(response, token, user_data)
    ip = request.client.host if request.client else ""
    if has_profile:
        background_tasks.add_task(
            record_auth_activity,
            uid,
            email,
            "login",
            name,
            year_val,
            ip,
            origin_provider,
        )
    else:
        background_tasks.add_task(
            _ensure_supabase_and_record,
            uid,
            email,
            name,
            year_val,
            ip,
            origin_provider,
        )
    return {
        "ok": True,
        "mode": "smtp" if (GMAIL_USER and GMAIL_APP_PASSWORD) else "local-demo",
        "user": user_data,
        "access_token": token,
        "terms_accepted": terms_accepted,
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
    prefs = get_user_preferences(str(user_data.get("id", "")))
    local_rec = _load_local_users().get(str(user_data.get("email", "")).strip().lower())
    if local_rec and isinstance(local_rec.get("preferences"), dict):
        prefs = {**prefs, **local_rec["preferences"]}

    return {
        "ok": True,
        "mode": "supabase" if get_supabase_client() is not None else "local-demo",
        "user": user_data,
        "access_token": btechx_session or token or _create_local_token(user_data),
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
    }

    if (
        updated["light_theme"] == bool(current.get("light_theme", False))
        and updated["minimal_mode"] == bool(current.get("minimal_mode", False))
        and updated["selected_year"] == int(current.get("selected_year") or user_data.get("year") or 1)
    ):
        return {"ok": True, "preferences": updated, "unchanged": True}

    save_user_preferences(uid, updated)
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


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key="btechx_token", path="/")
    response.delete_cookie(key="btechx_session", path="/")
    response.delete_cookie(key="btechx_refresh", path="/")
    return {"ok": True}


def _get_public_base_url(request: Request) -> str:
    xf_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    xf_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if xf_host:
        proto = xf_proto or ("https" if os.getenv("VERCEL") else request.url.scheme)
        return f"{proto}://{xf_host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _sanitize_next_target(raw_next: str) -> str:
    n = (raw_next or "").strip()
    if n and not n.startswith("/") and "//" not in n and "\\" not in n and re.fullmatch(r"[a-zA-Z0-9_.\-/?=&]+", n):
        return n
    return ""


@router.get("/google")
def google_oauth_url(request: Request, response: Response, next: str = ""):
    if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
        base_url = _get_public_base_url(request)
        redirect_uri = f"{base_url}/api/auth/google/callback"
        safe_next = _sanitize_next_target(next)
        nonce = secrets.token_hex(10)
        state_token = _create_local_token({"oauth_nonce": nonce, "next": safe_next}, ttl_seconds=600)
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
                "scope": "openid email profile",
                "state": state_token,
                "prompt": "select_account",
                "access_type": "online",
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
    if error or not code or not state or not btechx_oauth_state:
        resp = RedirectResponse(url="/login.html?google_error=1", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

    state_payload = _verify_local_token(state)
    if not state_payload or not hmac.compare_digest(
        str(state_payload.get("oauth_nonce", "")), str(btechx_oauth_state)
    ):
        resp = RedirectResponse(url="/login.html?google_error=1", status_code=302)
        resp.delete_cookie(key="btechx_oauth_state", path="/")
        return resp

    safe_next = _sanitize_next_target(str(state_payload.get("next", "")))
    base_url = _get_public_base_url(request)
    redirect_uri = f"{base_url}/api/auth/google/callback"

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

    prof_info = get_profile_auth_info(email)
    has_profile = bool(prof_info and prof_info.get("id"))
    uid = (
        prof_info["id"]
        if has_profile
        else (get_auth_user_id_by_email(email) or str(uuid.uuid5(uuid.NAMESPACE_DNS, f"btechx:{email}")))
    )
    name = str(g_user.get("name") or email.split("@")[0] or "Student").strip()[:80]
    terms_accepted = bool(prof_info.get("terms_accepted")) if prof_info else False
    year_val = 1

    users = _load_local_users()
    local_rec = users.get(email)
    if local_rec and not prof_info:
        terms_accepted = bool(local_rec.get("terms_accepted", False))
        uid = local_rec.get("id") or uid
        year_val = int(local_rec.get("year") or 1)
    elif not prof_info and not local_rec:
        users[email] = {
            "id": uid,
            "name": name,
            "email": email,
            "year": year_val,
            "provider": "google",
            "terms_accepted": False,
        }
        try:
            _save_local_users(users)
        except Exception:
            pass

    user_data = {
        "id": uid,
        "name": name,
        "email": email,
        "year": year_val,
        "provider": "google",
        "login_method": "google",
        "terms_accepted": terms_accepted,
    }
    session_token = _create_local_token(user_data)
    target_url = "/login.html?google_done=1"
    if safe_next:
        target_url += f"&next={quote(safe_next, safe='')}"

    resp = RedirectResponse(url=target_url, status_code=302)
    resp.delete_cookie(key="btechx_oauth_state", path="/")
    _set_auth_cookie(resp, session_token, user_data)
    _TOKEN_CACHE[hashlib.sha256(session_token.encode("utf-8")).hexdigest()] = (
        time.time() + _TOKEN_CACHE_TTL_S,
        user_data,
    )

    ip = request.client.host if request.client else ""
    if has_profile:
        background_tasks.add_task(record_auth_activity, uid, email, "login", name, year_val, ip, "google")
    else:
        background_tasks.add_task(_ensure_supabase_and_record, uid, email, name, year_val, ip, "google")
    return resp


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
