"""Tests for FailureGuard circuit breaker and state-fingerprint auto-reset."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from saltfish.db import Database
from saltfish.guard import FailureGuard, compute_state_fingerprint


def test_failure_guard_pause_notify_and_auto_reset(tmp_path: Path) -> None:
    db = Database(tmp_path / "saltfish.db")
    guard = FailureGuard(db, threshold=2, pause_seconds=7200)
    t0 = datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc)

    state_file = tmp_path / "alt.json"
    state_file.write_text('{"cookies":[]}', encoding="utf-8")
    fp1 = compute_state_fingerprint([state_file])

    r1 = guard.record_failure("task_a", "login_required", state_fingerprint=fp1, now=t0)
    assert r1["opened_circuit"] is False
    assert guard.should_skip("task_a", state_fingerprint=fp1, now=t0).skip is False

    r2 = guard.record_failure("task_a", "login_required", state_fingerprint=fp1, now=t0 + timedelta(minutes=5))
    assert r2["opened_circuit"] is True
    assert r2["should_notify"] is True  # Notifies once when circuit opens

    # Same day skip -> suppressed notification
    s1 = guard.should_skip("task_a", state_fingerprint=fp1, now=t0 + timedelta(minutes=10))
    assert s1.skip is True
    assert s1.should_notify is False

    # Next day while still paused -> notifies once for the new day
    s2 = guard.should_skip("task_a", state_fingerprint=fp1, now=t0 + timedelta(hours=1, minutes=10))
    assert s2.skip is True
    assert s2.should_notify is True

    # Same new day subsequent check -> suppressed again
    s2b = guard.should_skip("task_a", state_fingerprint=fp1, now=t0 + timedelta(hours=1, minutes=20))
    assert s2b.skip is True
    assert s2b.should_notify is False

    # Updating state file changes fingerprint -> automatically resets circuit breaker
    state_file.write_text('{"cookies":[{"name":"cookie2","value":"new"}]}', encoding="utf-8")
    fp2 = compute_state_fingerprint([state_file])
    assert fp2 != fp1
    s3 = guard.should_skip("task_a", state_fingerprint=fp2, now=t0 + timedelta(hours=1, minutes=25))
    assert s3.skip is False
