"""Account cookie pool management endpoints (zero raw cookie leakage)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from saltfish.accounts import (
    has_auth_cookie,
    import_cookie_header,
    list_account_files,
    load_cookies_from_state_file,
    normalize_cdp_cookie,
)
from saltfish.config import AppConfig, load_config
from saltfish.db import Database
from saltfish.web.auth import require_auth
from saltfish.web.scan_runner import ScanAlreadyRunningError, ScanRunner

router = APIRouter(prefix="/api/accounts", tags=["accounts"], dependencies=[Depends(require_auth)])

_SAFE_ACCOUNT_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


def _runtime(request: Request) -> tuple[Path, AppConfig, Database]:
    root_dir: Path = request.app.state.root_dir
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    db = Database(app_config.storage.db_path)
    return root_dir, app_config, db


def _sanitize_slug(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "default").strip()).strip("_") or "default"
    return slug[:64]


class ImportJsonPayload(BaseModel):
    name: str = "default"
    raw_json: str


class ImportHeaderPayload(BaseModel):
    name: str = "default"
    header: str


@router.get("")
def list_accounts(request: Request) -> dict[str, Any]:
    _, app_config, _ = _runtime(request)
    accounts_dir = app_config.accounts.accounts_dir
    files = list_account_files(accounts_dir)
    items: list[dict[str, Any]] = []
    for path in files:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).astimezone().isoformat(
            timespec="seconds"
        )
        try:
            cookies = load_cookies_from_state_file(path)
            items.append(
                {
                    "name": path.stem,
                    "cookie_count": len(cookies),
                    "has_login_cookies": has_auth_cookie(cookies),
                    "updated_at": mtime,
                    "error": "",
                }
            )
        except Exception as exc:
            items.append(
                {
                    "name": path.stem,
                    "cookie_count": 0,
                    "has_login_cookies": False,
                    "updated_at": mtime,
                    "error": str(exc),
                }
            )

    profile_cookies = app_config.browser.profile_dir / "Default" / "Network" / "Cookies"
    return {
        "strategy": app_config.accounts.strategy,
        "cooldown_sec": app_config.accounts.cooldown_sec,
        "has_chrome_profile": profile_cookies.exists(),
        "accounts": items,
    }


@router.post("/import-json")
def import_json_account(payload: ImportJsonPayload, request: Request) -> dict[str, Any]:
    _, app_config, db = _runtime(request)
    try:
        parsed = json.loads(payload.raw_json)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"JSON 解析失败：{exc}",
        ) from exc

    if isinstance(parsed, dict):
        raw_cookies = parsed.get("cookies")
        if not isinstance(raw_cookies, list):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="JSON 对象缺少 'cookies' 数组字段。",
            )
    elif isinstance(parsed, list):
        raw_cookies = parsed
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="状态 JSON 必须是包含 cookies 的对象或 Cookie 数组。",
        )

    normalized: list[dict[str, Any]] = []
    for item in raw_cookies:
        if isinstance(item, dict):
            norm = normalize_cdp_cookie(item)
            if norm is not None:
                normalized.append(norm)
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="未解析出有效的 Cookie 条目。",
        )

    slug = _sanitize_slug(payload.name)
    accounts_dir = app_config.accounts.accounts_dir
    accounts_dir.mkdir(parents=True, exist_ok=True)
    dest = accounts_dir / f"{slug}.json"
    dest.write_text(json.dumps({"cookies": normalized}, ensure_ascii=False, indent=2), encoding="utf-8")
    db.clear_guard_state()
    return {
        "ok": True,
        "name": slug,
        "cookie_count": len(normalized),
        "has_login_cookies": has_auth_cookie(normalized),
    }


@router.post("/import-header")
def import_header_account(payload: ImportHeaderPayload, request: Request) -> dict[str, Any]:
    _, app_config, db = _runtime(request)
    try:
        info = import_cookie_header(
            payload.header,
            app_config.accounts.accounts_dir,
            name=_sanitize_slug(payload.name),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.clear_guard_state()
    return {
        "ok": True,
        "name": info["name"],
        "cookie_count": info["cookie_count"],
        "has_login_cookies": info["has_login_cookies"],
    }


@router.delete("/{name}")
def remove_account(name: str, request: Request) -> dict[str, Any]:
    if not _SAFE_ACCOUNT_NAME_RE.match(name):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的账号名称。")
    _, app_config, _ = _runtime(request)
    base = app_config.accounts.accounts_dir.resolve()
    target = (base / f"{name}.json").resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未找到账号：{name}")
    target.unlink()
    return {"ok": True, "removed": name}


@router.post("/check-login")
def check_login(request: Request) -> dict[str, Any]:
    runner: ScanRunner = request.app.state.scan_runner
    try:
        return runner.run_check_login()
    except ScanAlreadyRunningError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/open-login")
def open_login(request: Request) -> dict[str, Any]:
    runner: ScanRunner = request.app.state.scan_runner
    try:
        return runner.launch_login_chrome()
    except ScanAlreadyRunningError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
