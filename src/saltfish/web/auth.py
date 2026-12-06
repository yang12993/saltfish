"""Site-wide local password authentication with scrypt hashing and signed HttpOnly cookies."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response, status

from saltfish.config import load_web_auth, save_web_auth

SESSION_COOKIE_NAME = "saltfish_session"
SESSION_TTL_SECONDS = 30 * 86400
_MIN_PASSWORD_LEN = 4


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    """Hash a password using scrypt and return (hex_digest, salt_hex)."""
    if len(password) < _MIN_PASSWORD_LEN:
        raise ValueError(f"密码长度至少需要 {_MIN_PASSWORD_LEN} 位。")
    used_salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=used_salt.encode("utf-8"),
        n=16384,
        r=8,
        p=1,
        dklen=32,
    ).hex()
    return digest, used_salt


def verify_password(password: str, auth_data: dict[str, Any]) -> bool:
    """Verify password against stored scrypt hash in constant time."""
    expected_hash = str(auth_data.get("password_hash") or "")
    salt = str(auth_data.get("salt") or "")
    if not expected_hash or not salt or not password:
        return False
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("utf-8"),
        n=16384,
        r=8,
        p=1,
        dklen=32,
    ).hex()
    return hmac.compare_digest(digest, expected_hash)


def is_auth_initialized(root_dir: Path) -> bool:
    """Return True if a local Web password has already been configured."""
    auth_data = load_web_auth(root_dir)
    return bool(auth_data.get("password_hash") and auth_data.get("salt"))


def set_local_password(root_dir: Path, password: str, *, bump_version: bool = True) -> dict[str, Any]:
    """Set or update the local Web password inside gitignored data/secrets.json."""
    existing = load_web_auth(root_dir)
    digest, salt = hash_password(password)
    session_secret = str(existing.get("session_secret") or "") or secrets.token_hex(32)
    version = int(existing.get("token_version") or 0)
    if bump_version or version <= 0:
        version += 1

    payload = {
        "password_hash": digest,
        "salt": salt,
        "session_secret": session_secret,
        "token_version": version,
    }
    save_web_auth(root_dir, payload)
    return payload


def create_session_token(auth_data: dict[str, Any], *, now_ts: int | None = None) -> str:
    """Create a signed `exp.version.sig` session token."""
    secret = str(auth_data.get("session_secret") or "")
    version = int(auth_data.get("token_version") or 1)
    if not secret:
        raise ValueError("Missing session_secret in web_auth configuration.")
    now = int(time.time()) if now_ts is None else int(now_ts)
    exp = now + SESSION_TTL_SECONDS
    body = f"{exp}.{version}"
    sig = hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_session_token(token: str, auth_data: dict[str, Any], *, now_ts: int | None = None) -> bool:
    """Validate token signature, expiration, and token_version."""
    if not token or not auth_data:
        return False
    secret = str(auth_data.get("session_secret") or "")
    expected_version = int(auth_data.get("token_version") or 1)
    if not secret:
        return False

    parts = token.split(".")
    if len(parts) != 3:
        return False
    exp_raw, ver_raw, sig = parts
    try:
        exp = int(exp_raw)
        version = int(ver_raw)
    except ValueError:
        return False

    if version != expected_version:
        return False
    now = int(time.time()) if now_ts is None else int(now_ts)
    if exp < now:
        return False

    body = f"{exp}.{version}"
    expected_sig = hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def attach_session_cookie(response: Response, auth_data: dict[str, Any]) -> None:
    """Set HttpOnly SameSite=Lax cookie (Secure=False for LAN HTTP compatibility)."""
    token = create_session_token(auth_data)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=False,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def is_request_authenticated(request: Request) -> bool:
    root_dir: Path = request.app.state.root_dir
    auth_data = load_web_auth(root_dir)
    if not auth_data.get("password_hash"):
        return False
    token = request.cookies.get(SESSION_COOKIE_NAME, "")
    return verify_session_token(token, auth_data)


def require_auth(request: Request) -> None:
    """FastAPI dependency enforcing valid site-wide session cookie."""
    if not is_request_authenticated(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未登录或登录态已过期，请先输入本地管理密码。",
        )
