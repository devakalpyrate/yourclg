import base64
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Cookie, Header, HTTPException, Response
from pydantic import BaseModel, Field

from backend.config import BASE_DIR, LOCAL_AUTH_SECRET
from backend.supabase_client import get_supabase_client

router = APIRouter(prefix="/api/auth", tags=["auth"])
LOCAL_USERS_FILE = BASE_DIR / "backend" / ".local_users.json"
TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60


class SignupRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=6, max_length=128)
    year: int = Field(default=1, ge=1, le=4)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=6, max_length=128)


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
    data = {**user_payload, "exp": int(time.time()) + TOKEN_TTL_SECONDS}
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


def _set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key="btechx_token",
        value=token,
        httponly=True,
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
def signup(payload: SignupRequest, response: Response):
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
            }
            token = getattr(session_obj, "access_token", "") if session_obj else ""
            if token:
                _set_auth_cookie(response, token)
            return {
                "ok": True,
                "mode": "supabase",
                "user": user_data,
                "access_token": token,
                "needs_email_verification": not bool(token),
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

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
def login(payload: LoginRequest, response: Response):
    email = _normalize_email(payload.email)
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
            }
            token = getattr(session_obj, "access_token", "")
            if not token:
                raise HTTPException(status_code=401, detail="Invalid login session.")
            _set_auth_cookie(response, token)
            return {
                "ok": True,
                "mode": "supabase",
                "user": user_data,
                "access_token": token,
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=401, detail=str(exc))

    users = _load_local_users()
    record = users.get(email)
    if not record or not _verify_password(payload.password, record.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user_data = {
        "id": record["id"],
        "name": record["name"],
        "email": record["email"],
        "year": record.get("year", 1),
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
    authorization: Optional[str] = Header(default=None),
    btechx_token: Optional[str] = Cookie(default=None),
):
    token = _extract_token(authorization, btechx_token)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated.")

    sb = get_supabase_client()
    if sb is not None:
        try:
            res = sb.auth.get_user(token)
            user_obj = getattr(res, "user", None)
            if not user_obj:
                raise HTTPException(status_code=401, detail="Invalid token.")
            meta = getattr(user_obj, "user_metadata", {}) or {}
            return {
                "ok": True,
                "mode": "supabase",
                "user": {
                    "id": getattr(user_obj, "id", ""),
                    "name": meta.get("name", ""),
                    "email": getattr(user_obj, "email", ""),
                    "year": meta.get("year", 1),
                },
            }
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=401, detail="Session expired or invalid.")

    payload = _verify_local_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Session expired or invalid.")

    return {
        "ok": True,
        "mode": "local-demo",
        "user": {
            "id": payload.get("id", ""),
            "name": payload.get("name", ""),
            "email": payload.get("email", ""),
            "year": payload.get("year", 1),
        },
    }


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key="btechx_token", path="/")
    return {"ok": True}
