"""Thread-safe Chrome scan/login runner with in-memory ring buffer and SSE broadcasting."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from saltfish.accounts import load_cookies_from_state_file, resolve_session_plan
from saltfish.browser import check_login_state, open_chrome_cdp
from saltfish.config import load_config, load_watchlist
from saltfish.db import Database
from saltfish.scraper import check_items_availability, run_scan
from saltfish.sold_pruner import prune_sold_deals


def _ts_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class ScanAlreadyRunningError(RuntimeError):
    """Raised when attempting to start a Chrome operation while one is active."""


class ScanRunner:
    """Coordinates manual Web scans, login checks, and SSE log streaming."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self._lock = threading.Lock()
        self._running = False
        self._current_action = ""
        self._current_task: str | None = None
        self._started_at = ""
        self._finished_at = ""
        self._last_summary: dict[str, Any] | None = None
        self._last_error = ""
        self._logs: deque[dict[str, Any]] = deque(maxlen=500)
        self._seq = 0
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = set()

    def _publish(self, event_type: str, message: str, payload: dict[str, Any] | None = None) -> None:
        self._seq += 1
        entry = {
            "seq": self._seq,
            "time": _ts_now(),
            "type": event_type,
            "message": message,
            "payload": payload or {},
        }
        if event_type == "log":
            self._logs.append(entry)

        dead: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = []
        for loop, queue in list(self._subscribers):
            if loop.is_closed():
                dead.append((loop, queue))
                continue
            try:
                loop.call_soon_threadsafe(queue.put_nowait, entry)
            except Exception:
                dead.append((loop, queue))
        for item in dead:
            self._subscribers.discard(item)

    def subscribe(self) -> tuple[asyncio.Queue[dict[str, Any]], list[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        pair = (loop, queue)
        with self._lock:
            self._subscribers.add(pair)
            history = list(self._logs)
        return queue, history

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers = {pair for pair in self._subscribers if pair[1] is not queue}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "action": self._current_action,
                "current_task": self._current_task,
                "started_at": self._started_at,
                "finished_at": self._finished_at,
                "last_summary": self._last_summary,
                "last_error": self._last_error,
                "logs": list(self._logs)[-120:],
            }

    def start_scan(
        self,
        *,
        task_id: str | None = None,
        guest: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                raise ScanAlreadyRunningError("当前已有扫描或登录检测正在运行，请等待完成。")
            self._running = True
            self._current_action = "scan"
            self._current_task = task_id or "all"
            self._started_at = _ts_now()
            self._last_error = ""
            self._logs.clear()
            self._publish(
                "log",
                f"准备启动本地 Chrome 扫描（任务：{self._current_task}，guest={guest}，dry_run={dry_run}）...",
            )

        thread = threading.Thread(
            target=self._run_scan_worker,
            args=(task_id, guest, dry_run),
            daemon=True,
        )
        thread.start()
        return self.status()

    def _run_scan_worker(self, task_id: str | None, guest: bool, dry_run: bool) -> None:
        summary_compact: dict[str, Any] | None = None
        error_msg = ""
        try:
            app_config = load_config(self.root_dir / "config.yaml", root_dir=self.root_dir)
            db = Database(app_config.storage.db_path)
            tasks = load_watchlist(self.root_dir / "watchlist.yaml")
            if task_id:
                tasks = [t for t in tasks if t.id == task_id]
                if not tasks:
                    raise ValueError(f"未找到监控任务：{task_id}")

            summary = run_scan(
                app_config,
                tasks,
                db,
                dry_run=dry_run,
                force_guest=guest,
                log_callback=lambda msg: self._publish("log", msg),
            )
            summary_compact = {k: v for k, v in summary.items() if k != "candidates"}
            self._publish(
                "log",
                "扫描汇总：" + json.dumps(summary_compact, ensure_ascii=False),
            )
        except Exception as exc:
            error_msg = str(exc)
            self._publish("log", f"[ERROR] 扫描异常：{error_msg}")
        finally:
            with self._lock:
                self._running = False
                self._finished_at = _ts_now()

    def start_prune_sold(
        self,
        *,
        limit: int | None = None,
        force: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                raise ScanAlreadyRunningError("当前已有扫描或检测任务正在运行，请稍后再试。")
            self._running = True
            self._current_action = "prune-sold"
            self._current_task = f"limit={limit or 'default'}"
            self._started_at = _ts_now()
            self._last_error = ""
            self._logs.clear()
            self._publish("log", f"准备启动已售推荐商品巡检（force={force}，dry_run={dry_run}）...")

        thread = threading.Thread(
            target=self._run_prune_worker,
            args=(limit, force, dry_run),
            daemon=True,
        )
        thread.start()
        return self.status()

    def _run_prune_worker(self, limit: int | None, force: bool, dry_run: bool) -> None:
        summary: dict[str, Any] | None = None
        error_msg = ""
        try:
            app_config = load_config(self.root_dir / "config.yaml", root_dir=self.root_dir)
            db = Database(app_config.storage.db_path)
            summary = prune_sold_deals(
                app_config,
                db,
                limit=limit,
                force=force,
                dry_run=dry_run,
                log_callback=lambda msg: self._publish("log", msg),
            )
            self._publish("log", "已售巡检结果：" + json.dumps(summary, ensure_ascii=False))
        except Exception as exc:
            error_msg = str(exc)
            self._publish("log", f"[ERROR] 已售巡检异常：{error_msg}")
        finally:
            with self._lock:
                self._running = False
                self._finished_at = _ts_now()
                if summary is not None:
                    self._last_summary = summary
                self._last_error = error_msg
                self._publish(
                    "done",
                    error_msg or "已售巡检完成",
                    {"summary": summary, "error": error_msg, "running": False},
                )
                if summary_compact is not None:
                    self._last_summary = summary_compact
                self._last_error = error_msg
                self._publish(
                    "done",
                    error_msg or "扫描已完成",
                    {"summary": summary_compact, "error": error_msg, "running": False},
                )

    def run_check_login(self) -> dict[str, Any]:
        with self._lock:
            if self._running:
                raise ScanAlreadyRunningError("当前已有扫描任务正在使用 Chrome，请稍后再检测登录态。")
            self._running = True
            self._current_action = "check-login"
            self._current_task = None
            self._started_at = _ts_now()
            self._last_error = ""

        try:
            app_config = load_config(self.root_dir / "config.yaml", root_dir=self.root_dir)
            plan = resolve_session_plan(None, app_config)
            cookies = (
                load_cookies_from_state_file(plan.state_files[0])
                if (plan.mode == "account_state" and plan.state_files)
                else None
            )
            ephemeral = plan.mode != "profile"
            with open_chrome_cdp(
                app_config.browser,
                for_login=False,
                cookies=cookies,
                ephemeral_profile=ephemeral,
            ) as cdp:
                logged_in, gate = check_login_state(cdp)
                return {
                    "logged_in": logged_in,
                    "gate": gate,
                    "session_mode": plan.mode,
                    "account": plan.state_files[0].stem if plan.state_files else None,
                }
        finally:
            with self._lock:
                self._running = False
                self._finished_at = _ts_now()

    def start_prune_sold(
        self,
        *,
        limit: int | None = None,
        force: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                raise ScanAlreadyRunningError("当前已有扫描或检测任务正在运行，请稍后再试。")
            self._running = True
            self._current_action = "prune-sold"
            self._current_task = f"limit={limit or 'default'}"
            self._started_at = _ts_now()
            self._last_error = ""
            self._logs.clear()
            self._publish("log", f"准备启动已售推荐商品巡检（force={force}，dry_run={dry_run}）...")

        thread = threading.Thread(
            target=self._run_prune_worker,
            args=(limit, force, dry_run),
            daemon=True,
        )
        thread.start()
        return self.status()

    def _run_prune_worker(self, limit: int | None, force: bool, dry_run: bool) -> None:
        summary: dict[str, Any] | None = None
        error_msg = ""
        try:
            app_config = load_config(self.root_dir / "config.yaml", root_dir=self.root_dir)
            db = Database(app_config.storage.db_path)
            summary = prune_sold_deals(
                app_config,
                db,
                limit=limit,
                force=force,
                dry_run=dry_run,
                log_callback=lambda msg: self._publish("log", msg),
            )
            self._publish("log", "已售巡检结果：" + json.dumps(summary, ensure_ascii=False))
        except Exception as exc:
            error_msg = str(exc)
            self._publish("log", f"[ERROR] 已售巡检异常：{error_msg}")
        finally:
            with self._lock:
                self._running = False
                self._finished_at = _ts_now()
                if summary is not None:
                    self._last_summary = summary
                self._last_error = error_msg
                self._publish(
                    "done",
                    error_msg or "已售巡检完成",
                    {"summary": summary, "error": error_msg, "running": False},
                )

    def launch_login_chrome(self) -> dict[str, Any]:
        """Launch visible interactive `saltfish login` in a local console window on the host PC."""
        if Path("/.dockerenv").exists() or (sys.platform != "win32" and not os.environ.get("DISPLAY")):
            return {
                "ok": False,
                "message": "当前运行在 Docker 无头容器内，无法弹出桌面扫码窗口。请直接在本页导入小号 JSON 或粘贴 Cookie 请求头（或在 Windows 宿主机运行 saltfish login）。",
            }
        with self._lock:
            if self._running:
                raise ScanAlreadyRunningError("当前已有 Chrome 任务在运行，请稍后再打开扫码登录。")

        creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen(
            [sys.executable, "-m", "saltfish", "--root", str(self.root_dir), "login"],
            cwd=str(self.root_dir),
            creationflags=creationflags,
        )
        return {
            "ok": True,
            "message": "已在电脑桌面打开独立 Chrome 扫码登录窗口与终端，请在电脑上完成登录后按 Enter 保存会话。",
        }

    def check_item_availability(self, item_id: str, item_url: str) -> dict[str, Any]:
        """Run a live Chrome availability check for one item under the Chrome lock."""
        with self._lock:
            if self._running:
                raise ScanAlreadyRunningError("当前已有扫描任务正在使用 Chrome，请稍后再检测在售状态。")
            self._running = True
            self._current_action = "check-availability"
            self._current_task = item_id
            self._started_at = _ts_now()

        try:
            app_config = load_config(self.root_dir / "config.yaml", root_dir=self.root_dir)
            result = check_items_availability(app_config, {item_id: item_url}).get(item_id)
            return result or {
                "checked": False,
                "available": True,
                "item_status": None,
                "item_status_str": "",
                "reason": "no_result",
            }
        finally:
            with self._lock:
                self._running = False
                self._finished_at = _ts_now()

    def start_prune_sold(
        self,
        *,
        limit: int | None = None,
        force: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running:
                raise ScanAlreadyRunningError("当前已有扫描或检测任务正在运行，请稍后再试。")
            self._running = True
            self._current_action = "prune-sold"
            self._current_task = f"limit={limit or 'default'}"
            self._started_at = _ts_now()
            self._last_error = ""
            self._logs.clear()
            self._publish("log", f"准备启动已售推荐商品巡检（force={force}，dry_run={dry_run}）...")

        thread = threading.Thread(
            target=self._run_prune_worker,
            args=(limit, force, dry_run),
            daemon=True,
        )
        thread.start()
        return self.status()

    def _run_prune_worker(self, limit: int | None, force: bool, dry_run: bool) -> None:
        summary: dict[str, Any] | None = None
        error_msg = ""
        try:
            app_config = load_config(self.root_dir / "config.yaml", root_dir=self.root_dir)
            db = Database(app_config.storage.db_path)
            summary = prune_sold_deals(
                app_config,
                db,
                limit=limit,
                force=force,
                dry_run=dry_run,
                log_callback=lambda msg: self._publish("log", msg),
            )
            self._publish("log", "已售巡检结果：" + json.dumps(summary, ensure_ascii=False))
        except Exception as exc:
            error_msg = str(exc)
            self._publish("log", f"[ERROR] 已售巡检异常：{error_msg}")
        finally:
            with self._lock:
                self._running = False
                self._finished_at = _ts_now()
                if summary is not None:
                    self._last_summary = summary
                self._last_error = error_msg
                self._publish(
                    "done",
                    error_msg or "已售巡检完成",
                    {"summary": summary, "error": error_msg, "running": False},
                )
