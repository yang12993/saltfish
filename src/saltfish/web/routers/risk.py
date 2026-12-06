"""Blacklist and FailureGuard circuit breaker admin endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel

from saltfish.config import load_config
from saltfish.db import Database
from saltfish.web.auth import require_auth

router = APIRouter(prefix="/api", tags=["risk"], dependencies=[Depends(require_auth)])


def _db(request: Request) -> Database:
    root_dir: Path = request.app.state.root_dir
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    return Database(app_config.storage.db_path)


class BlacklistPayload(BaseModel):
    kind: str
    value: str
    reason: str = ""


class GuardResetPayload(BaseModel):
    task_id: str | None = None


@router.get("/blacklist")
def get_blacklist(
    request: Request,
    kind: str | None = Query(None, pattern="^(seller|item)$"),
    q: str = "",
) -> dict[str, Any]:
    rows = _db(request).list_blacklist(kind=kind)
    cleaned_q = q.strip().lower()
    if cleaned_q:
        rows = [
            r
            for r in rows
            if cleaned_q in str(r.get("value") or "").lower()
            or cleaned_q in str(r.get("reason") or "").lower()
        ]
    return {"items": rows}


@router.post("/blacklist")
def add_blacklist(payload: BlacklistPayload, request: Request) -> dict[str, Any]:
    db = _db(request)
    try:
        db.add_blacklist(payload.kind, payload.value, reason=payload.reason)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/blacklist")
def delete_blacklist(
    request: Request,
    kind: str = Query(..., pattern="^(seller|item)$"),
    value: str = Query(..., min_length=1),
) -> dict[str, Any]:
    removed = _db(request).remove_blacklist(kind, value)
    if removed == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该黑名单记录。")
    return {"ok": True, "removed": removed}


@router.get("/guard")
def get_guard(request: Request) -> dict[str, Any]:
    return {"states": _db(request).list_guard_states()}


@router.post("/guard/reset")
def reset_guard(payload: GuardResetPayload, request: Request) -> dict[str, Any]:
    cleared = _db(request).clear_guard_state(payload.task_id or None)
    return {"ok": True, "cleared": cleared}
