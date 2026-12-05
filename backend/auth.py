import base64
import hashlib
import hmac
import json
import os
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
from urllib.parse import quote
from fastapi import APIRouter, BackgroundTasks, Cookie, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.config import (
    BASE_DIR,
    GMAIL_APP_PASSWORD,
    GMAIL_USER,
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


class OtpSendRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)


class OtpVerifyRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    token: str = Field(min_length=4, max_length=12)
    year: int = Field(default=1, ge=1, le=4)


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


def _ensure_supabase_auth_user(email: str, name: str, year_val: int) -> str:
    """Ensure user exists in Supabase auth.users when using Gmail SMTP OTP, returning their UUID."""
    if SUPABASE_SERVICE_ROLE_KEY and SUPABASE_URL:
        try:
            req = urllib.request.Request(
                f"{SUPABASE_URL.rstrip('/')}/auth/v1/admin/users",
                data=json.dumps(
                    {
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
            with urllib.request.urlopen(req, timeout=8) as resp:
                created = json.loads(resp.read().decode("utf-8"))
                if created.get("id"):
                    return str(created["id"])
        except Exception:
            pass
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"btechx:{email}"))


@router.post("/otp/send")
def send_email_otp(payload: OtpSendRequest, request: Request, response: Response):
    _check_rate_limit(request, "otp_send", limit=5, window_s=60)
    email = _normalize_email(payload.email)

    if GMAIL_USER and GMAIL_APP_PASSWORD:
        code = f"{secrets.randbelow(1000000):06d}"
        try:
            _send_otp_gmail(email, code)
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
        except Exception:
            # Fall back to Supabase HTTPS OTP if outbound SMTP ports (465/587) are blocked on this network
            pass

    sb = get_supabase_client()
    if sb is not None:
        response.delete_cookie(key="btechx_otp_challenge", path="/")
        try:
            sb.auth.sign_in_with_otp(
                {"email": email, "options": {"should_create_user": True}}
            )
            return {
                "ok": True,
                "mode": "supabase",
                "message": f"Verification code / login link sent to {email}. Please check your inbox or spam folder.",
            }
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=_safe_auth_error(exc, "Could not send OTP to this email. Please try again."),
            )

    code = f"{secrets.randbelow(1000000):06d}"
    _LOCAL_OTPS[email] = (code, time.time() + 600)
    return {
        "ok": True,
        "mode": "local-demo",
        "message": f"Local demo OTP generated for {email}: {code}",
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
        raise HTTPException(status_code=400, detail="Please enter the verification code.")

    if GMAIL_USER and GMAIL_APP_PASSWORD and (btechx_otp_challenge or email in _LOCAL_OTPS):
        entry = _LOCAL_OTPS.get(email)
        mem_ok = bool(entry and time.time() <= entry[1] and hmac.compare_digest(entry[0], code))
        cookie_ok = _verify_otp_challenge_token(btechx_otp_challenge, email, code)
        if not (mem_ok or cookie_ok):
            raise HTTPException(status_code=401, detail="Invalid or expired OTP code.")
        _LOCAL_OTPS.pop(email, None)
        response.delete_cookie(key="btechx_otp_challenge", path="/")

        prof_info = get_profile_auth_info(email)
        uid = prof_info["id"] if prof_info and prof_info.get("id") else ""
        name = email.split("@")[0] if email else "Student"
        year_val = int(payload.year or 1)
        if not uid:
            uid = _ensure_supabase_auth_user(email, name, year_val)
        terms_accepted = bool(prof_info.get("terms_accepted")) if prof_info else False
        origin_provider = (
            str(prof_info.get("auth_provider", "otp")).lower()
            if prof_info and prof_info.get("auth_provider") == "email"
            else "otp"
        )
        can_change_pw = origin_provider == "email"
        pw_status = "Password Set" if can_change_pw else "Email OTP"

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
        return {
            "ok": True,
            "mode": "smtp",
            "user": user_data,
            "access_token": token,
            "terms_accepted": terms_accepted,
        }

    sb = get_supabase_client()
    if sb is not None:
        try:
            res = sb.auth.verify_otp({"email": email, "token": code, "type": "email"})
            user_obj = getattr(res, "user", None)
            session_obj = getattr(res, "session", None)
            if not user_obj or not session_obj:
                raise HTTPException(status_code=401, detail="Invalid or expired OTP code.")

            uid = getattr(user_obj, "id", "")
            meta = getattr(user_obj, "user_metadata", {}) or {}
            prof_info = get_profile_auth_info(email, uid)
            terms_accepted = bool(prof_info.get("terms_accepted")) if prof_info else False

            origin_provider = (
                str(prof_info.get("auth_provider", "otp")).lower()
                if prof_info and prof_info.get("auth_provider") == "email"
                else "otp"
            )
            can_change_pw = origin_provider == "email"
            pw_status = "Password Set" if can_change_pw else "Email OTP"

            name = (
                meta.get("name")
                or meta.get("full_name")
                or (email.split("@")[0] if email else "Student")
            )
            year_val = int(meta.get("year") or payload.year or 1)
            user_data = {
                "id": uid,
                "name": name,
                "email": getattr(user_obj, "email", email) or email,
                "year": year_val,
                "provider": origin_provider,
                "login_method": "otp",
                "can_change_password": can_change_pw,
                "password_status": pw_status,
                "terms_accepted": terms_accepted,
            }
            access_token = getattr(session_obj, "access_token", "")
            refresh_tok = getattr(session_obj, "refresh_token", "")
            if not access_token:
                raise HTTPException(status_code=401, detail="Invalid OTP session.")

            _set_auth_cookie(response, access_token, user_data, refresh_tok or None)
            _TOKEN_CACHE[hashlib.sha256(access_token.encode("utf-8")).hexdigest()] = (
                time.time() + _TOKEN_CACHE_TTL_S,
                user_data,
            )
            ip = request.client.host if request.client else ""
            background_tasks.add_task(
                record_auth_activity,
                uid,
                user_data["email"],
                "login",
                name,
                year_val,
                ip,
                origin_provider,
            )
            return {
                "ok": True,
                "mode": "supabase",
                "user": user_data,
                "access_token": access_token,
                "terms_accepted": terms_accepted,
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=401,
                detail=_safe_auth_error(exc, "Invalid or expired OTP code."),
            )

    entry = _LOCAL_OTPS.get(email)
    if not entry or time.time() > entry[1] or not hmac.compare_digest(entry[0], code):
        raise HTTPException(status_code=401, detail="Invalid or expired OTP code.")
    _LOCAL_OTPS.pop(email, None)

    users = _load_local_users()
    record = users.get(email)
    if not record:
        record = {
            "id": secrets.token_hex(8),
            "name": email.split("@")[0],
            "email": email,
            "year": payload.year or 1,
            "provider": "otp",
            "password_status": "Email OTP",
            "terms_accepted": False,
        }
        users[email] = record
        _save_local_users(users)

    terms_accepted = bool(record.get("terms_accepted", False))
    user_data = {
        "id": record["id"],
        "name": record.get("name", email.split("@")[0]),
        "email": record["email"],
        "year": record.get("year", 1),
        "provider": record.get("provider", "otp"),
        "login_method": "otp",
        "can_change_password": bool(record.get("password_hash")),
        "password_status": record.get("password_status", "Email OTP"),
        "terms_accepted": terms_accepted,
    }
    token = _create_local_token(user_data)
    _set_auth_cookie(response, token, user_data)
    return {
        "ok": True,
        "mode": "local-demo",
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
