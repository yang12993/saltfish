"""Account state JSON pool (compatible with ai-goofish-monitor Chrome extension) and session routing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from saltfish.config import AppConfig, WatchTask

_LOGIN_COOKIE_NAMES = {"cookie2", "unb", "sgcookie", "_tb_token_", "havana_lgc_exp"}
_VALID_SAMESITE = {"Strict", "Lax", "None"}


@dataclass(frozen=True)
class SessionPlan:
    """Resolved browser session plan for a task."""

    mode: str  # "account_state" | "profile" | "guest"
    state_files: list[Path]


def _normalize_same_site(raw: Any) -> str | None:
    val = str(raw or "").strip().lower()
    if val in ("no_restriction", "none"):
        return "None"
    if val == "lax":
        return "Lax"
    if val == "strict":
        return "Strict"
    return None


def normalize_cdp_cookie(cookie: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize Playwright / Chrome-extension / EditThisCookie JSON into CDP Network.setCookies format."""
    name = str(cookie.get("name") or "").strip()
    value = cookie.get("value")
    if not name or value is None:
        return None

    out: dict[str, Any] = {
        "name": name,
        "value": str(value),
        "domain": str(cookie.get("domain") or ".goofish.com"),
        "path": str(cookie.get("path") or "/"),
    }
    if "secure" in cookie:
        out["secure"] = bool(cookie["secure"])
    if "httpOnly" in cookie:
        out["httpOnly"] = bool(cookie["httpOnly"])

    same_site = _normalize_same_site(cookie.get("sameSite"))
    if same_site in _VALID_SAMESITE:
        out["sameSite"] = same_site

    expires = cookie.get("expires")
    if expires is None:
        expires = cookie.get("expirationDate")
    if isinstance(expires, (int, float)) and expires > 0:
        out["expires"] = float(expires)

    return out


def load_cookies_from_state_file(path: Path) -> list[dict[str, Any]]:
    """Load cookies from either `{cookies: [...]}` snapshot JSON or raw cookie list JSON."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        cookies_raw = raw.get("cookies")
        if not isinstance(cookies_raw, list):
            raise ValueError(f"State file {path} is missing a 'cookies' list.")
    elif isinstance(raw, list):
        cookies_raw = raw
    else:
        raise ValueError(f"State file {path} must be a JSON object or array of cookies.")

    normalized: list[dict[str, Any]] = []
    for item in cookies_raw:
        if isinstance(item, dict):
            norm = normalize_cdp_cookie(item)
            if norm is not None:
                normalized.append(norm)
    return normalized


def has_auth_cookie(cookies: list[dict[str, Any]]) -> bool:
    names = {str(c.get("name") or "") for c in cookies if c.get("value")}
    return bool(names & _LOGIN_COOKIE_NAMES)


def list_account_files(accounts_dir: Path) -> list[Path]:
    if not accounts_dir.exists():
        return []
    return sorted(p for p in accounts_dir.glob("*.json") if p.is_file())


def parse_cookie_header(header_text: str, domain: str = ".goofish.com") -> list[dict[str, Any]]:
    """Parse a raw HTTP Cookie header string into CDP Network.setCookies entries."""
    cleaned = str(header_text or "").strip()
    if cleaned.lower().startswith("cookie:"):
        cleaned = cleaned[7:].strip()

    cookies: list[dict[str, Any]] = []
    for part in cleaned.split(";"):
        segment = part.strip()
        if not segment or "=" not in segment:
            continue
        name, value = segment.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        cookies.append(
            {
                "name": name,
                "value": value,
                "domain": domain,
                "path": "/",
                "secure": True,
            }
        )
    return cookies


def import_cookie_header(
    header_text: str,
    accounts_dir: Path,
    name: str = "default",
    domain: str = ".goofish.com",
) -> dict[str, Any]:
    """Parse a raw Cookie header string and persist as an account JSON state file."""
    cookies = parse_cookie_header(header_text, domain=domain)
    if not cookies:
        raise ValueError("No valid key=value cookie pairs found in header.")

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "default").strip()).strip("_") or "default"
    accounts_dir.mkdir(parents=True, exist_ok=True)
    dest = accounts_dir / f"{slug}.json"
    dest.write_text(json.dumps({"cookies": cookies}, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "name": slug,
        "path": str(dest.resolve()),
        "cookie_count": len(cookies),
        "has_login_cookies": has_auth_cookie(cookies),
    }


def import_state_file(src_path: Path, accounts_dir: Path, name: str | None = None) -> dict[str, Any]:
    """Validate and copy a Chrome-extension/Playwright cookie state JSON into accounts_dir."""
    resolved_src = src_path.resolve()
    if not resolved_src.exists():
        raise FileNotFoundError(f"Source state file not found: {resolved_src}")

    cookies = load_cookies_from_state_file(resolved_src)
    if not cookies:
        raise ValueError(f"No valid cookies found in {resolved_src}.")

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or resolved_src.stem).strip()).strip("_") or "account"
    accounts_dir.mkdir(parents=True, exist_ok=True)
    dest = accounts_dir / f"{slug}.json"
    dest.write_text(json.dumps({"cookies": cookies}, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "name": slug,
        "path": str(dest.resolve()),
        "cookie_count": len(cookies),
        "has_login_cookies": has_auth_cookie(cookies),
    }


def resolve_session_plan(
    task: WatchTask | None,
    app_config: AppConfig,
    *,
    force_guest: bool = False,
) -> SessionPlan:
    """Resolve whether to run with account JSON pool, persistent profile, or clean guest mode."""
    if force_guest:
        return SessionPlan(mode="guest", state_files=[])

    strategy = (task.account_strategy if task and task.account_strategy else app_config.accounts.strategy).lower()
    if strategy == "guest":
        return SessionPlan(mode="guest", state_files=[])

    accounts_dir = app_config.accounts.accounts_dir
    pool_files = list_account_files(accounts_dir)

    if strategy == "fixed":
        raw_file = task.account_state_file if task else ""
        if raw_file:
            candidate = Path(raw_file)
            if not candidate.is_absolute():
                candidate = (app_config.root_dir / candidate).resolve()
            if not candidate.exists() and (accounts_dir / raw_file).exists():
                candidate = (accounts_dir / raw_file).resolve()
            if candidate.exists():
                return SessionPlan(mode="account_state", state_files=[candidate])
        if pool_files:
            return SessionPlan(mode="account_state", state_files=[pool_files[0]])
        return SessionPlan(mode="guest", state_files=[])

    if strategy == "rotate":
        if pool_files:
            return SessionPlan(mode="account_state", state_files=pool_files)
        return SessionPlan(mode="guest", state_files=[])

    # strategy == "auto"
    if pool_files:
        return SessionPlan(mode="account_state", state_files=pool_files)

    profile_cookies = app_config.browser.profile_dir / "Default" / "Network" / "Cookies"
    if app_config.browser.profile_dir.exists() and profile_cookies.exists():
        return SessionPlan(mode="profile", state_files=[])

    return SessionPlan(mode="guest", state_files=[])
