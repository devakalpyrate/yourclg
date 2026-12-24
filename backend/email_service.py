"""Transactional email service for BTechX 6-digit sign-in (OTP) codes.

Deliverability & DNS Setup Notes (for your custom sending domain, e.g. btechx.online):
1. SPF (TXT record on root/sending domain):
   - Resend:   v=spf1 include:_spf.resend.com ~all
   - SendGrid: v=spf1 include:sendgrid.net ~all
2. DKIM (CNAME or TXT records provided in your provider's Domain Verification dashboard):
   - Example (Resend): resend._domainkey.btechx.online -> <provider-dkim-target>
   - Ensures cryptographic signing of every outbound OTP email.
3. DMARC (TXT record on _dmarc.btechx.online):
   - v=DMARC1; p=quarantine; rua=mailto:dmarc@btechx.online; adkim=s; aspf=s
   - Aligns From-domain with SPF/DKIM so Gmail/Outlook/Yahoo do not flag OTPs as spam.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import urllib.error
import urllib.request
from typing import Any, Callable, Optional

from backend.config import (
    ALLOW_DEV_OTP,
    EMAIL_PROVIDER,
    FROM_EMAIL,
    FROM_NAME,
    OTP_SECRET,
    RESEND_API_KEY,
    SENDGRID_API_KEY,
)

logger = logging.getLogger("btechx.email")

_FREE_EMAIL_DOMAINS = frozenset({
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "ymail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "icloud.com",
})

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_sender_email(from_email: str) -> str:
    """Ensure FROM_EMAIL is a valid address on a custom domain (never free @gmail.com)."""
    clean = (from_email or "").strip().lower()
    if not _EMAIL_RE.match(clean):
        raise ValueError("FROM_EMAIL must be a valid email address on a verified custom domain.")
    domain = clean.rsplit("@", 1)[-1]
    if domain in _FREE_EMAIL_DOMAINS:
        raise ValueError(
            f"FROM_EMAIL domain '{domain}' is not allowed; configure a verified custom domain (e.g. noreply@btechx.online)."
        )
    return clean


def generate_otp_code(digits: int = 6) -> str:
    """Generate a cryptographically random numeric OTP code."""
    if digits < 4 or digits > 10:
        raise ValueError("OTP digits must be between 4 and 10.")
    return f"{secrets.randbelow(10 ** digits):0{digits}d}"


def hash_otp_code(email: str, code: str, secret: str = "") -> str:
    """Compute keyed HMAC-SHA256 hash of (email, code) so plaintext OTPs are never stored."""
    key = (secret or OTP_SECRET).encode("utf-8")
    msg = f"{(email or '').strip().lower()}:{(code or '').strip()}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_otp_hash(email: str, code: str, expected_hash: str, secret: str = "") -> bool:
    """Constant-time verification of a user-submitted OTP code against its stored HMAC hash."""
    if not expected_hash:
        return False
    actual = hash_otp_code(email, code, secret=secret)
    return hmac.compare_digest(actual, str(expected_hash))


def resolve_email_provider(explicit_provider: Optional[str] = None) -> str:
    """Determine active provider: 'resend', 'sendgrid', or dev-only 'console'."""
    prov = (explicit_provider if explicit_provider is not None else EMAIL_PROVIDER).strip().lower()
    if prov in ("resend", "sendgrid"):
        return prov
    if prov == "console":
        return "console" if (ALLOW_DEV_OTP and not os.getenv("VERCEL")) else ""
    if RESEND_API_KEY:
        return "resend"
    if SENDGRID_API_KEY:
        return "sendgrid"
    if ALLOW_DEV_OTP and not os.getenv("VERCEL"):
        return "console"
    return ""


def is_email_service_configured() -> bool:
    """Return True if a transactional email API key or dev console mode is ready."""
    prov = resolve_email_provider()
    if prov == "resend":
        return bool(RESEND_API_KEY)
    if prov == "sendgrid":
        return bool(SENDGRID_API_KEY)
    if prov == "console":
        return True
    return False


def build_sign_in_code_email_payload(
    *,
    to: str,
    code: str,
    expires_in_minutes: int = 10,
    from_email: Optional[str] = None,
    from_name: Optional[str] = None,
) -> dict[str, str]:
    """Build dark-card HTML and plain-text fallback payload for a 6-digit Sign-In Code email."""
    recipient = (to or "").strip().lower()
    if not _EMAIL_RE.match(recipient):
        raise ValueError("Invalid recipient email address.")
    clean_code = str(code or "").strip()
    if not re.fullmatch(r"\d{6}", clean_code):
        raise ValueError("Sign-in code must be a 6-digit numeric string.")
    ttl_min = max(1, int(expires_in_minutes or 10))

    sender_email = validate_sender_email(from_email or FROM_EMAIL)
    sender_name = (from_name or FROM_NAME or "BTechX").strip()
    from_header = f"{sender_name} <{sender_email}>"

    esc = html.escape
    spaced_code = esc(clean_code)
    subject = f"{clean_code} is your {sender_name} Sign-In Code"

    html_body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Sign-In Code</title>
</head>
<body style="margin:0;padding:0;background-color:#000000;color:#ffffff;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Inter,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#000000;padding:36px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:460px;background-color:#09090b;border:1px solid #27272a;border-radius:18px;padding:32px 28px;">
          <tr>
            <td style="font-size:13px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#a1a1aa;padding-bottom:14px;">
              {esc(sender_name)}
            </td>
          </tr>
          <tr>
            <td style="font-size:24px;font-weight:700;line-height:1.25;color:#ffffff;padding-bottom:10px;">
              Sign-In Code
            </td>
          </tr>
          <tr>
            <td style="font-size:14px;line-height:1.6;color:#d4d4d8;padding-bottom:24px;">
              Enter this 6-digit verification code to sign in to your account.
            </td>
          </tr>
          <tr>
            <td align="center" style="padding-bottom:24px;">
              <div style="background-color:#18181b;border:1px solid #3f3f46;border-radius:12px;padding:18px 20px;font-family:'SFMono-Regular',Consolas,'Liberation Mono',Menlo,Courier,monospace;font-size:34px;font-weight:700;letter-spacing:10px;color:#ffffff;text-align:center;">
                {spaced_code}
              </div>
            </td>
          </tr>
          <tr>
            <td style="font-size:13px;line-height:1.5;color:#a1a1aa;padding-bottom:8px;">
              Valid for <strong style="color:#ffffff;">{ttl_min} minutes</strong>.
            </td>
          </tr>
          <tr>
            <td style="font-size:13px;line-height:1.5;color:#a1a1aa;border-top:1px solid #27272a;padding-top:16px;">
              Never share this code with anyone. If you did not request this sign-in, you can safely ignore this email.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    text_body = (
        f"{sender_name} - Sign-In Code\n\n"
        f"Enter this 6-digit verification code to sign in to your account:\n\n"
        f"    {clean_code}\n\n"
        f"Valid for {ttl_min} minutes.\n"
        f"Never share this code with anyone. If you did not request this sign-in, you can ignore this email.\n"
    )

    return {
        "from": from_header,
        "from_email": sender_email,
        "from_name": sender_name,
        "to": recipient,
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }


def _default_http_post(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int = 8) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {"ok": True, "status": resp.status}


def send_sign_in_code_email(
    *,
    to: str,
    code: str,
    expires_in_minutes: int = 10,
    provider: Optional[str] = None,
    from_email: Optional[str] = None,
    from_name: Optional[str] = None,
    mailer_client: Optional[Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Send a 6-digit sign-in code email via Resend, SendGrid, or dev console mock."""
    msg = build_sign_in_code_email_payload(
        to=to,
        code=code,
        expires_in_minutes=expires_in_minutes,
        from_email=from_email,
        from_name=from_name,
    )
    active_provider = resolve_email_provider(provider)
    post_fn = mailer_client or _default_http_post

    if active_provider == "resend":
        if not RESEND_API_KEY and mailer_client is None:
            raise RuntimeError("RESEND_API_KEY is not configured.")
        res = post_fn(
            "https://api.resend.com/emails",
            {"Authorization": f"Bearer {RESEND_API_KEY}"},
            {
                "from": msg["from"],
                "to": [msg["to"]],
                "subject": msg["subject"],
                "html": msg["html"],
                "text": msg["text"],
            },
        )
        return {"ok": True, "provider": "resend", "id": res.get("id", ""), "to": msg["to"]}

    if active_provider == "sendgrid":
        if not SENDGRID_API_KEY and mailer_client is None:
            raise RuntimeError("SENDGRID_API_KEY is not configured.")
        res = post_fn(
            "https://api.sendgrid.com/v3/mail/send",
            {"Authorization": f"Bearer {SENDGRID_API_KEY}"},
            {
                "personalizations": [{"to": [{"email": msg["to"]}]}],
                "from": {"email": msg["from_email"], "name": msg["from_name"]},
                "subject": msg["subject"],
                "content": [
                    {"type": "text/plain", "value": msg["text"]},
                    {"type": "text/html", "value": msg["html"]},
                ],
            },
        )
        return {"ok": True, "provider": "sendgrid", "id": res.get("id", ""), "to": msg["to"]}

    if active_provider == "console":
        logger.info(
            "[DEV CONSOLE EMAIL] From=%s To=%s Subject=%s Code=%s (Valid %dm)",
            msg["from"],
            msg["to"],
            msg["subject"],
            code,
            expires_in_minutes,
        )
        return {"ok": True, "provider": "console", "id": "console-dev", "to": msg["to"]}

    raise RuntimeError("No transactional email provider is configured.")


def sendSignInCodeEmail(
    options: Optional[dict[str, Any]] = None,
    *,
    to: Optional[str] = None,
    code: Optional[str] = None,
    expiresInMinutes: int = 10,
    mailer_client: Optional[Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """CamelCase helper matching `sendSignInCodeEmail({ to, code, expiresInMinutes })`."""
    opts = options or {}
    return send_sign_in_code_email(
        to=str(opts.get("to") if to is None else to),
        code=str(opts.get("code") if code is None else code),
        expires_in_minutes=int(opts.get("expiresInMinutes", expiresInMinutes)),
        mailer_client=mailer_client,
    )
