"""Watchlist task CRUD endpoints synchronized with watchlist.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from saltfish.config import (
    WatchTask,
    load_watchlist,
    parse_watch_task,
    save_watchlist,
    watch_task_to_dict,
)
from saltfish.web.auth import require_auth

router = APIRouter(prefix="/api/tasks", tags=["tasks"], dependencies=[Depends(require_auth)])


class TaskPayload(BaseModel):
    id: str
    name: str = ""
    enabled: bool = True
    keyword: str
    min_price: float | None = None
    max_price: float | None = None
    personal_only: bool = False
    free_shipping: bool = False
    new_publish_option: str = ""
    region: str = ""
    decision_mode: str = "ai"
    keyword_rules: list[str] = Field(default_factory=list)
    account_strategy: str = ""
    account_state_file: str = ""
    must_include_any: list[str] = Field(default_factory=list)
    must_include_all: list[str] = Field(default_factory=list)
    exclude_words: list[str] = Field(default_factory=list)
    exclude_seller_tags: list[str] = Field(default_factory=list)
    cities: list[str] = Field(default_factory=list)
    max_pages: int | None = None
    ocr_profile: str = ""
    exclude_pickup_only: bool = False
    ai_criteria: str = ""


class TaskTogglePayload(BaseModel):
    enabled: bool


def _watchlist_path(request: Request) -> Path:
    root_dir: Path = request.app.state.root_dir
    return root_dir / "watchlist.yaml"


def _load_or_empty(path: Path) -> list[WatchTask]:
    if not path.exists():
        return []
    return load_watchlist(path)


def _serialize_task(task: WatchTask) -> dict[str, Any]:
    data = watch_task_to_dict(task)
    data["ai_criteria"] = task.ai_criteria
    return data


@router.get("")
def list_tasks(request: Request) -> dict[str, Any]:
    tasks = _load_or_empty(_watchlist_path(request))
    return {"tasks": [_serialize_task(t) for t in tasks]}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_task(payload: TaskPayload, request: Request) -> dict[str, Any]:
    path = _watchlist_path(request)
    tasks = _load_or_empty(path)
    existing_ids = {t.id for t in tasks}
    try:
        new_task = parse_watch_task(payload.model_dump(), existing_ids=existing_ids)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    tasks.append(new_task)
    save_watchlist(path, tasks)
    return {"ok": True, "task": _serialize_task(new_task)}


@router.put("/{task_id}")
def update_task(task_id: str, payload: TaskPayload, request: Request) -> dict[str, Any]:
    path = _watchlist_path(request)
    tasks = _load_or_empty(path)
    idx = next((i for i, t in enumerate(tasks) if t.id == task_id), -1)
    if idx < 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未找到任务：{task_id}")

    data = payload.model_dump()
    data["id"] = task_id
    other_ids = {t.id for t in tasks if t.id != task_id}
    try:
        updated = parse_watch_task(data, existing_ids=other_ids)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    tasks[idx] = updated
    save_watchlist(path, tasks)
    return {"ok": True, "task": _serialize_task(updated)}


@router.patch("/{task_id}/toggle")
def toggle_task(task_id: str, payload: TaskTogglePayload, request: Request) -> dict[str, Any]:
    path = _watchlist_path(request)
    tasks = _load_or_empty(path)
    idx = next((i for i, t in enumerate(tasks) if t.id == task_id), -1)
    if idx < 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未找到任务：{task_id}")

    raw = watch_task_to_dict(tasks[idx])
    raw["enabled"] = payload.enabled
    tasks[idx] = parse_watch_task(raw)
    save_watchlist(path, tasks)
    return {"ok": True, "enabled": payload.enabled}


@router.delete("/{task_id}")
def delete_task(task_id: str, request: Request) -> dict[str, Any]:
    path = _watchlist_path(request)
    tasks = _load_or_empty(path)
    filtered = [t for t in tasks if t.id != task_id]
    if len(filtered) == len(tasks):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未找到任务：{task_id}")
    save_watchlist(path, filtered)
    return {"ok": True, "deleted": task_id}
