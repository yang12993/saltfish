"""Scan trigger, live SSE logs, run history, and Antigravity decision audit logs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from saltfish.config import load_config
from saltfish.db import Database
from saltfish.web.auth import require_auth
from saltfish.web.scan_runner import ScanAlreadyRunningError, ScanRunner

router = APIRouter(prefix="/api/runs", tags=["runs"], dependencies=[Depends(require_auth)])


class ScanTriggerPayload(BaseModel):
    task_id: str | None = None
    guest: bool = False
    dry_run: bool = False


class PruneSoldPayload(BaseModel):
    limit: int | None = None
    force: bool = True
    dry_run: bool = False


def _runtime(request: Request) -> tuple[Path, Database, ScanRunner]:
    root_dir: Path = request.app.state.root_dir
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    return root_dir, Database(app_config.storage.db_path), request.app.state.scan_runner


@router.get("/status")
def runs_status(request: Request) -> dict[str, Any]:
    _, _, runner = _runtime(request)
    return runner.status()


@router.post("/scan")
def trigger_scan(payload: ScanTriggerPayload, request: Request) -> dict[str, Any]:
    _, _, runner = _runtime(request)
    try:
        return runner.start_scan(
            task_id=payload.task_id or None,
            guest=payload.guest,
            dry_run=payload.dry_run,
        )
    except ScanAlreadyRunningError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/prune-sold")
def trigger_prune_sold(payload: PruneSoldPayload, request: Request) -> dict[str, Any]:
    _, _, runner = _runtime(request)
    try:
        return runner.start_prune_sold(
            limit=payload.limit,
            force=payload.force,
            dry_run=payload.dry_run,
        )
    except ScanAlreadyRunningError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/stream")
async def stream_logs(request: Request) -> StreamingResponse:
    runner: ScanRunner = request.app.state.scan_runner
    queue, history = runner.subscribe()

    async def event_generator() -> AsyncIterator[str]:
        try:
            for item in history[-100:]:
                yield f"event: {item['type']}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: {entry['type']}\ndata: {json.dumps(entry, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            runner.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/history")
def list_scan_history(request: Request, limit: int = 30) -> dict[str, Any]:
    _, db, _ = _runtime(request)
    return {"runs": db.list_runs(limit=limit)}


@router.get("/decisions")
def list_decisions(request: Request, limit: int = 20) -> dict[str, Any]:
    root_dir: Path = request.app.state.root_dir
    decisions_dir = root_dir / "data" / "decisions"
    records: list[dict[str, Any]] = []
    if decisions_dir.exists():
        candidates = []
        pending = decisions_dir / "pending.json"
        if pending.is_file():
            candidates.append(pending)
        archived = sorted(decisions_dir.glob("applied_*.json"), reverse=True)[: max(1, min(limit, 50))]
        candidates.extend(archived)

        for file_path in candidates:
            try:
                raw = json.loads(file_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            marks = raw.get("marks") or []
            blacklists = raw.get("blacklist") or []
            notifications = raw.get("notifications") or []
            records.append(
                {
                    "filename": file_path.name,
                    "is_pending": file_path.name == "pending.json",
                    "marks_count": len(marks),
                    "blacklist_count": len(blacklists),
                    "notifications_count": len(notifications),
                    "marks": marks,
                    "blacklist": blacklists,
                    "notifications": [
                        {
                            "item_id": n.get("item_id", ""),
                            "title": n.get("title", ""),
                            "score": n.get("score"),
                            "has_scripts": bool(n.get("inquiry_script") or n.get("bargain_script")),
                        }
                        for n in notifications
                        if isinstance(n, dict)
                    ],
                }
            )
    return {"decisions": records}
