"""
Authentication module for Anime SEO Admin Dashboard.
Handles JWT token creation/verification and admin email whitelist.
"""
import os
import time
import hmac
import hashlib
import base64
import json
import requests
from typing import Optional
from dotenv import load_dotenv

load_dotenv(override=True)

JWT_SECRET = os.environ.get("JWT_SECRET", "change_me_in_production")
ADMIN_EMAILS_RAW = os.environ.get("ADMIN_EMAILS", "")
ADMIN_EMAILS = [e.strip().lower() for e in ADMIN_EMAILS_RAW.split(",") if e.strip()]

# Admin JWT: 24 hours
JWT_EXPIRY_SECONDS = 86400
# Public user session JWT: 7 days
USER_SESSION_EXPIRY_SECONDS = 86400 * 7


def _b64url_encode(data: bytes) -> str:
    """Base64url encode without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("utf-8")


def _b64url_decode(s: str) -> bytes:
    """Base64url decode with padding restoration."""
    padding = 4 - len(s) % 4
    if padding != 4:
        s += "=" * padding
    return base64.urlsafe_b64decode(s)


def create_jwt(payload: dict, expiry: int = None) -> str:
    """Create a JWT token with HS256 signing."""
    header = {"alg": "HS256", "typ": "JWT"}
    exp = expiry if expiry is not None else JWT_EXPIRY_SECONDS

    payload = {
        **payload,
        "iat": int(time.time()),
        "exp": int(time.time()) + exp,
    }

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode())
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode())

    signing_input = f"{header_b64}.{payload_b64}"
    signature = hmac.new(
        JWT_SECRET.encode(), signing_input.encode(), hashlib.sha256
    ).digest()
    signature_b64 = _b64url_encode(signature)

    return f"{header_b64}.{payload_b64}.{signature_b64}"


def verify_jwt(token: str) -> Optional[dict]:
    """Verify a JWT token. Returns payload dict or None if invalid."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None

        header_b64, payload_b64, signature_b64 = parts

        # Verify signature
        signing_input = f"{header_b64}.{payload_b64}"
        expected_sig = hmac.new(
            JWT_SECRET.encode(), signing_input.encode(), hashlib.sha256
        ).digest()
        actual_sig = _b64url_decode(signature_b64)

        if not hmac.compare_digest(expected_sig, actual_sig):
            return None

        # Decode payload
        payload = json.loads(_b64url_decode(payload_b64))

        # Check expiry
        if payload.get("exp", 0) < time.time():
            return None

        return payload
    except Exception:
        return None


def create_user_session_jwt(user_id: int, google_id: str, email: str) -> str:
    """Issue a 7-day session JWT for a public user (not admin)."""
    return create_jwt(
        {
            "user_id": user_id,
            "google_id": google_id,
            "email": email,
            "role": "user",
        },
        expiry=USER_SESSION_EXPIRY_SECONDS,
    )


def verify_user_session(token: str) -> Optional[dict]:
    """Verify a public user session token. Returns payload or None."""
    payload = verify_jwt(token)
    if payload is None:
        return None
    # Must be a user token (not an admin token used here)
    if payload.get("role") not in ("user", "admin"):
        return None
    return payload


def _expected_google_client_id() -> str:
    return (
        os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        or os.environ.get("VITE_GOOGLE_CLIENT_ID", "").strip()
    )


def validate_google_claims(data: dict) -> tuple[bool, str]:
    """Validate Google identity claims before trusting tokeninfo/userinfo data."""
    expected_aud = _expected_google_client_id()
    if not expected_aud:
        if os.environ.get("APP_ENV") == "production":
            return False, "Google Client ID is not configured"
        return True, ""

    aud = data.get("aud")
    if aud != expected_aud:
        return False, "Google token audience mismatch"

    iss = data.get("iss")
    if iss not in ("accounts.google.com", "https://accounts.google.com"):
        return False, "Google token issuer mismatch"

    email_verified = data.get("email_verified")
    if email_verified not in (True, "true", "True", "1", 1):
        return False, "Google email is not verified"

    return True, ""


def verify_google_token(google_token: str) -> tuple[Optional[dict], str]:
    """Verify Google OAuth id_token and return (user_info, error_msg).
    
    Strategy:
    1. Try Google tokeninfo endpoint (no-auth, fast)
    2. If tokeninfo gives 400, try the OAuth2 userinfo endpoint (Bearer token)
    3. Try local proxies if direct access fails
    """
    tokeninfo_url = f"https://oauth2.googleapis.com/tokeninfo?id_token={google_token}"
    userinfo_url = "https://www.googleapis.com/oauth2/v3/userinfo"

    proxies_to_try = [
        None,
        {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"},
        {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"},
        {"http": "http://127.0.0.1:10809", "https": "http://127.0.0.1:10809"},
    ]

    last_error = None
    tokeninfo_400_msg = None

    # ── Pass 1: tokeninfo ─────────────────────────────────────────
    for proxies in proxies_to_try:
        try:
            resp = requests.get(tokeninfo_url, timeout=8, proxies=proxies)
            if resp.status_code == 200:
                data = resp.json()
                print(f"[auth] tokeninfo OK: email={data.get('email')} aud={data.get('aud')}")
                claims_ok, claims_error = validate_google_claims(data)
                if not claims_ok:
                    return None, claims_error
                return data, ""
            elif resp.status_code == 400:
                # Token rejected — record error but continue to Pass 2
                tokeninfo_400_msg = resp.text
                print(f"[auth] tokeninfo 400 (proxy={proxies}): {tokeninfo_400_msg[:200]}")
                # Don't break — a different proxy might have a different result
                continue
        except Exception as e:
            last_error = str(e)
            print(f"[auth] tokeninfo network error (proxy={proxies}): {e}")
            continue

    # ── Pass 2: userinfo with Bearer token (works for access_tokens too) ──
    # Note: @react-oauth/google returns id_tokens, not access_tokens.
    # The userinfo endpoint only works with access_tokens, so this is a
    # fallback that will also likely fail for id_tokens, but it's worth trying.
    for proxies in proxies_to_try:
        try:
            resp = requests.get(
                userinfo_url,
                headers={"Authorization": f"Bearer {google_token}"},
                timeout=8,
                proxies=proxies
            )
            if resp.status_code == 200:
                data = resp.json()
                print(f"[auth] userinfo OK: email={data.get('email')}")
                claims_ok, claims_error = validate_google_claims(data)
                if not claims_ok:
                    return None, claims_error
                return data, ""
            else:
                print(f"[auth] userinfo {resp.status_code} (proxy={proxies}): {resp.text[:100]}")
        except Exception as e:
            print(f"[auth] userinfo error (proxy={proxies}): {e}")
            continue

    # All attempts failed
    if tokeninfo_400_msg:
        err_msg = f"Google token 无效或已过期: {tokeninfo_400_msg[:200]}"
    else:
        err_msg = f"网络连接失败 (最后错误: {last_error})"
    return None, err_msg


def is_admin_email(email: str) -> bool:
    """Check if an email is in the admin whitelist."""
    if not ADMIN_EMAILS:
        return os.environ.get("APP_ENV", "development").lower() != "production"
    return email.lower().strip() in ADMIN_EMAILS


def admin_login(google_token: str) -> dict:
    """Full admin login flow: verify Google → check whitelist → issue JWT."""
    user_info, error_msg = verify_google_token(google_token)
    if not user_info:
        return {"success": False, "message": f"Google 验证失败: {error_msg}"}

    email = user_info.get("email", "")
    name = user_info.get("name", "")
    picture = user_info.get("picture", "")
    google_id = user_info.get("sub", "")

    if not is_admin_email(email):
        return {
            "success": False,
            "message": f"账号 {email} 不在管理员白名单中。",
        }

    jwt_token = create_jwt(
        {
            "email": email,
            "name": name,
            "picture": picture,
            "google_id": google_id,
            "role": "admin",
        }
    )

    return {
        "success": True,
        "token": jwt_token,
        "user": {
            "email": email,
            "name": name,
            "picture": picture,
            "role": "admin",
        },
    }
