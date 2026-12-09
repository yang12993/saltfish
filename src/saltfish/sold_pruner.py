"""Scheduled and on-demand live pruning of sold/off-shelf recommended deals."""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from saltfish.cleanup import _dir_size_and_files, _resolve_protected_dirs
from saltfish.config import AppConfig
from saltfish.db import Database
from saltfish.scraper import check_items_availability

_MAINTENANCE_STATE_KEY = "last_sold_prune_at"


def release_expired_item_images(
    app_config: AppConfig,
    db: Database,
    row: dict[str, Any],
    *,
    dry_run: bool = False,
) -> tuple[int, int]:
    """Delete unshared cached image directories for an expired item and clear local_images_json."""
    raw_images = [str(p).strip() for p in (row.get("local_images") or []) if str(p).strip()]
    base = app_config.storage.candidates_dir.resolve()
    if not raw_images or not base.exists():
        return 0, 0

    item_dirs, _ = _resolve_protected_dirs(raw_images, base)
    if not item_dirs:
        return 0, 0

    protected_dirs, _ = _resolve_protected_dirs(db.list_protected_image_paths(), base)
    removed_files = 0
    freed_bytes = 0

    for item_dir in sorted(item_dirs):
        if item_dir in protected_dirs:
            continue
        if item_dir == base or item_dir == (base / "synced").resolve():
            continue
        if not item_dir.exists() or not item_dir.is_dir():
            continue
        sz, fcnt = _dir_size_and_files(item_dir)
        removed_files += fcnt
        freed_bytes += sz
        if not dry_run:
            shutil.rmtree(item_dir, ignore_errors=True)

    if not dry_run:
        db.update_local_images(
            str(row.get("item_id") or ""),
            [],
            task_id=str(row.get("task_id") or "") or None,
        )
    return removed_files, freed_bytes


def _is_cooldown_active(
    last_iso: str,
    interval_hours: float,
    now_dt: datetime,
) -> tuple[bool, float]:
    cleaned = (last_iso or "").strip()
    if not cleaned or interval_hours <= 0:
        return False, 0.0
    try:
        last_dt = datetime.fromisoformat(cleaned)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=now_dt.tzinfo)
        elapsed_hours = (now_dt - last_dt).total_seconds() / 3600.0
        if elapsed_hours < interval_hours:
            return True, round(max(0.0, interval_hours - elapsed_hours), 2)
    except ValueError:
        return False, 0.0
    return False, 0.0


def prune_sold_deals(
    app_config: AppConfig,
    db: Database,
    *,
    limit: int | None = None,
    force: bool = False,
    dry_run: bool = False,
    cleanup_expired_images: bool | None = None,
    log_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Check active recommended deals on Goofish, expire sold ones, and free unshared image caches."""
    def _emit(msg: str) -> None:
        if log_callback is not None:
            try:
                log_callback(msg)
            except Exception:
                pass

    now_dt = datetime.now(timezone.utc).astimezone()
    interval_hours = float(app_config.maintenance.sold_check_interval_hours)
    batch_limit = max(1, int(limit if limit is not None else app_config.maintenance.sold_check_batch_size))
    do_cleanup_images = (
        app_config.maintenance.cleanup_expired_images
        if cleanup_expired_images is None
        else bool(cleanup_expired_images)
    )

    if not force:
        last_iso = db.get_maintenance_state(_MAINTENANCE_STATE_KEY)
        active, remaining_h = _is_cooldown_active(last_iso, interval_hours, now_dt)
        if active:
            return {
                "ok": True,
                "ran": False,
                "skipped_cooldown": True,
                "remaining_hours": remaining_h,
                "last_checked_at": last_iso,
                "candidates": 0,
                "checked": 0,
                "still_available": 0,
                "marked_expired": 0,
                "skipped_unchecked": 0,
                "gate_reason": "",
                "removed_files": 0,
                "freed_bytes": 0,
                "freed_mb": 0.0,
                "expired_items": [],
                "dry_run": dry_run,
            }

    recheck_hours = 0.0 if force else interval_hours
    due_rows = db.list_active_deals_for_availability_check(
        limit=batch_limit,
        min_recheck_hours=recheck_hours,
        now_dt=now_dt,
    )

    if not due_rows:
        _emit("[prune-sold] 当前没有待巡检的活跃推荐商品。")
        if not dry_run:
            db.set_maintenance_state(_MAINTENANCE_STATE_KEY, now_dt.isoformat(timespec="seconds"))
        return {
            "ok": True,
            "ran": True,
            "skipped_cooldown": False,
            "remaining_hours": 0.0,
            "candidates": 0,
            "checked": 0,
            "still_available": 0,
            "marked_expired": 0,
            "skipped_unchecked": 0,
            "gate_reason": "",
            "removed_files": 0,
            "freed_bytes": 0,
            "freed_mb": 0.0,
            "expired_items": [],
            "dry_run": dry_run,
        }

    targets: dict[str, str] = {}
    rows_by_item: dict[str, list[dict[str, Any]]] = {}
    for row in due_rows:
        iid = str(row.get("item_id") or "").strip()
        if not iid:
            continue
        rows_by_item.setdefault(iid, []).append(row)
        if iid not in targets:
            targets[iid] = str(row.get("item_url") or f"https://www.goofish.com/item?id={iid}")

    _emit(f"[prune-sold] 开始巡检 {len(targets)} 件活跃推荐商品在售状态...")
    live_results = check_items_availability(
        app_config,
        targets,
        delay_min_sec=1.5,
        delay_max_sec=3.0,
        log_callback=_emit,
    )

    checked = 0
    still_available = 0
    marked_expired = 0
    skipped_unchecked = 0
    gate_reason = ""
    removed_files = 0
    freed_bytes = 0
    expired_items: list[dict[str, Any]] = []
    now_iso = now_dt.isoformat(timespec="seconds")

    for iid, res in live_results.items():
        if not res.get("checked"):
            skipped_unchecked += 1
            reason_val = str(res.get("reason") or "")
            if reason_val.startswith("gate:") and not gate_reason:
                gate_reason = reason_val
            continue

        checked += 1
        if res.get("available", True):
            still_available += 1
            if not dry_run:
                db.record_availability_check(
                    iid,
                    available=True,
                    reason="available",
                    checked_at=now_iso,
                )
            continue

        reason_str = str(res.get("reason") or "sold_or_offshelf")
        marked_expired += 1
        sample_row = rows_by_item.get(iid, [{}])[0]
        expired_items.append(
            {
                "item_id": iid,
                "title": sample_row.get("title", ""),
                "reason": reason_str,
            }
        )
        if not dry_run:
            db.record_availability_check(
                iid,
                available=False,
                reason=reason_str,
                checked_at=now_iso,
            )
        if do_cleanup_images:
            for row in rows_by_item.get(iid, []):
                rf, fb = release_expired_item_images(app_config, db, row, dry_run=dry_run)
                removed_files += rf
                freed_bytes += fb

    if not dry_run and (checked > 0 or not gate_reason):
        db.set_maintenance_state(_MAINTENANCE_STATE_KEY, now_iso)

    freed_mb = round(freed_bytes / (1024 * 1024), 2)
    _emit(
        f"[prune-sold] 巡检完成：已检={checked}，仍在售={still_available}，"
        f"已售失效={marked_expired}，跳过={skipped_unchecked}，释放缓存={freed_mb} MB"
    )
    return {
        "ok": True,
        "ran": True,
        "skipped_cooldown": False,
        "remaining_hours": 0.0,
        "candidates": len(targets),
        "checked": checked,
        "still_available": still_available,
        "marked_expired": marked_expired,
        "skipped_unchecked": skipped_unchecked,
        "gate_reason": gate_reason,
        "removed_files": removed_files,
        "freed_bytes": freed_bytes,
        "freed_mb": freed_mb,
        "expired_items": expired_items,
        "dry_run": dry_run,
    }
