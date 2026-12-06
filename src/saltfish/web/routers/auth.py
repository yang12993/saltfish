"""Site-wide authentication endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from saltfish.config import load_web_auth
from saltfish.web.auth import (
    attach_session_cookie,
    clear_session_cookie,
    is_auth_initialized,
    is_request_authenticated,
    require_auth,
    set_local_password,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class PasswordPayload(BaseModel):
    password: str


class ChangePasswordPayload(BaseModel):
    current_password: str
    new_password: str


@router.get("/status")
def auth_status(request: Request) -> dict[str, bool]:
    root_dir: Path = request.app.state.root_dir
    initialized = is_auth_initialized(root_dir)
    authenticated = is_request_authenticated(request) if initialized else False
    return {"initialized": initialized, "authenticated": authenticated}


@router.post("/setup")
def auth_setup(payload: PasswordPayload, request: Request, response: Response) -> dict[str, bool]:
    root_dir: Path = request.app.state.root_dir
    if is_auth_initialized(root_dir):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="本地管理密码已初始化，请直接登录。",
        )
    try:
        auth_data = set_local_password(root_dir, payload.password.strip())
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    attach_session_cookie(response, auth_data)
    return {"ok": True, "initialized": True, "authenticated": True}


@router.post("/login")
def auth_login(payload: PasswordPayload, request: Request, response: Response) -> dict[str, bool]:
    root_dir: Path = request.app.state.root_dir
    if not is_auth_initialized(root_dir):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="尚未设置本地密码，请先完成首次初始化。",
        )
    auth_data = load_web_auth(root_dir)
    if not verify_password(payload.password, auth_data):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="密码错误，请重新输入。",
        )
    attach_session_cookie(response, auth_data)
    return {"ok": True, "authenticated": True}


@router.post("/logout")
def auth_logout(response: Response) -> dict[str, bool]:
    clear_session_cookie(response)
    return {"ok": True}


@router.post("/change-password", dependencies=[Depends(require_auth)])
def auth_change_password(
    payload: ChangePasswordPayload,
    request: Request,
    response: Response,
) -> dict[str, bool]:
    root_dir: Path = request.app.state.root_dir
    auth_data = load_web_auth(root_dir)
    if not verify_password(payload.current_password, auth_data):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="当前密码不正确。")
    try:
        updated = set_local_password(root_dir, payload.new_password.strip(), bump_version=True)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    attach_session_cookie(response, updated)
    return {"ok": True}
