"""FailureGuard circuit breaker for recurring scrape/auth failures."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from saltfish.db import Database


def _now_dt(now: datetime | None = None) -> datetime:
    return now or datetime.now(timezone.utc).astimezone()


def _parse_iso(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def compute_state_fingerprint(paths: list[Path]) -> str:
    """Compute a stable fingerprint from mtime/size of credential/profile files."""
    parts: list[str] = []
    for path in sorted(set(paths), key=lambda p: str(p)):
        if path.is_file():
            st = path.stat()
            parts.append(f"file:{path}:{st.st_mtime_ns}:{st.st_size}")
        elif path.is_dir():
            cookies_file = path / "Default" / "Network" / "Cookies"
            target = cookies_file if cookies_file.exists() else path
            st = target.stat()
            parts.append(f"dir:{target}:{st.st_mtime_ns}")
        else:
            parts.append(f"missing:{path}")
    joined = "|".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class SkipDecision:
    """Outcome of checking FailureGuard before running a task."""

    skip: bool
    should_notify: bool
    reason: str
    paused_until: str
    consecutive_failures: int


class FailureGuard:
    """SQLite-backed circuit breaker inspired by ai-goofish-monitor."""

    def __init__(self, db: Database, *, threshold: int = 2, pause_seconds: int = 7200) -> None:
        self.db = db
        self.threshold = max(1, threshold)
        self.pause_seconds = max(60, pause_seconds)

    def should_skip(
        self,
        task_id: str,
        *,
        state_fingerprint: str,
        now: datetime | None = None,
    ) -> SkipDecision:
        current = _now_dt(now)
        today = current.strftime("%Y-%m-%d")
        row = self.db.get_guard_state(task_id)
        if not row:
            return SkipDecision(False, False, "", "", 0)

        prev_fp = str(row.get("state_fingerprint") or "")
        if state_fingerprint and prev_fp and state_fingerprint != prev_fp:
            # Credentials or cookie files changed -> reset breaker automatically
            self.db.clear_guard_state(task_id)
            return SkipDecision(False, False, "credentials_updated", "", 0)

        paused_until_str = str(row.get("paused_until") or "")
        paused_until = _parse_iso(paused_until_str)
        consecutive = int(row.get("consecutive_failures") or 0)
        if paused_until and current < paused_until:
            should_notify = str(row.get("last_notified_date") or "") != today
            if should_notify:
                updated = dict(row)
                updated["last_notified_date"] = today
                self.db.upsert_guard_state(updated)
            return SkipDecision(
                skip=True,
                should_notify=should_notify,
                reason=str(row.get("last_reason") or "paused"),
                paused_until=paused_until_str,
                consecutive_failures=consecutive,
            )

        return SkipDecision(False, False, "not_paused", paused_until_str, consecutive)

    def record_failure(
        self,
        task_id: str,
        reason: str,
        *,
        state_fingerprint: str,
        immediate_pause: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        current = _now_dt(now)
        today = current.strftime("%Y-%m-%d")
        row = self.db.get_guard_state(task_id) or {"task_id": task_id}

        prev_fp = str(row.get("state_fingerprint") or "")
        if state_fingerprint and prev_fp and state_fingerprint != prev_fp:
            consecutive = 0
            last_notified_date = ""
        else:
            consecutive = int(row.get("consecutive_failures") or 0)
            last_notified_date = str(row.get("last_notified_date") or "")

        consecutive += 1
        effective_threshold = 1 if immediate_pause else self.threshold

        paused_until_str = ""
        should_notify = False
        opened_circuit = False

        if consecutive >= effective_threshold:
            paused_dt = current + timedelta(seconds=self.pause_seconds)
            paused_until_str = paused_dt.isoformat(timespec="seconds")
            opened_circuit = True
            if last_notified_date != today:
                last_notified_date = today
                should_notify = True

        new_state = {
            "task_id": task_id,
            "consecutive_failures": consecutive,
            "last_reason": (reason or "unknown_error")[:500],
            "last_failure_at": current.isoformat(timespec="seconds"),
            "paused_until": paused_until_str,
            "last_notified_date": last_notified_date,
            "state_fingerprint": state_fingerprint,
        }
        self.db.upsert_guard_state(new_state)
        return {
            "consecutive_failures": consecutive,
            "paused_until": paused_until_str,
            "opened_circuit": opened_circuit,
            "should_notify": should_notify,
        }

    def record_success(self, task_id: str) -> None:
        self.db.clear_guard_state(task_id)
