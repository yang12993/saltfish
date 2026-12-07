"""Safe retention cleanup for cached candidate images and old scan reports."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

from saltfish.config import AppConfig
from saltfish.db import Database


def _dir_size_and_files(path: Path) -> tuple[int, int]:
    total_bytes = 0
    file_count = 0
    if not path.exists():
        return 0, 0
    for dp, _, filenames in os.walk(path):
        for fname in filenames:
            file_count += 1
            try:
                total_bytes += os.path.getsize(os.path.join(dp, fname))
            except OSError:
                pass
    return total_bytes, file_count


def _latest_mtime(path: Path) -> float:
    try:
        newest = path.stat().st_mtime
    except OSError:
        return 0.0
    for dp, _, filenames in os.walk(path):
        for fname in filenames:
            try:
                mt = os.path.getmtime(os.path.join(dp, fname))
                if mt > newest:
                    newest = mt
            except OSError:
                pass
    return newest


def get_candidates_storage_stats(candidates_dir: Path) -> dict[str, Any]:
    """Return disk usage summary for data/candidates."""
    base = candidates_dir.resolve()
    if not base.exists():
        return {"run_dirs": 0, "file_count": 0, "total_bytes": 0, "total_mb": 0.0}
    run_dirs = sum(1 for entry in base.iterdir() if entry.is_dir())
    total_bytes, file_count = _dir_size_and_files(base)
    return {
        "run_dirs": run_dirs,
        "file_count": file_count,
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }


def _resolve_protected_dirs(raw_paths: list[str], candidates_dir: Path) -> tuple[set[Path], set[Path]]:
    """Map DB image paths (including cross-OS Windows/Linux paths) to protected item & run dirs."""
    base = candidates_dir.resolve()
    protected_item_dirs: set[Path] = set()
    protected_run_dirs: set[Path] = set()

    for raw in raw_paths:
        raw_str = str(raw).strip()
        if not raw_str:
            continue
        candidates: list[Path] = []
        p = Path(raw_str)
        if p.is_absolute():
            candidates.append(p)
        else:
            candidates.append(base / p)

        norm = raw_str.replace("\\", "/")
        marker = "/candidates/"
        idx = norm.lower().rfind(marker)
        if idx != -1:
            tail = norm[idx + len(marker) :].lstrip("/")
            if tail:
                candidates.append(base / tail)

        for cand in candidates:
            try:
                resolved = cand.resolve()
                if resolved.is_relative_to(base):
                    item_dir = resolved.parent
                    if item_dir != base:
                        protected_item_dirs.add(item_dir)
                        if item_dir.parent != base:
                            protected_run_dirs.add(item_dir.parent)
                    break
            except Exception:
                continue

    return protected_item_dirs, protected_run_dirs


def cleanup_old_candidates(
    app_config: AppConfig,
    db: Database,
    *,
    retention_days: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove expired rejected/filtered candidate dirs while preserving approved/notified/pending images."""
    base = app_config.storage.candidates_dir.resolve()
    days = app_config.storage.candidate_retention_days if retention_days is None else max(0, int(retention_days))
    before = get_candidates_storage_stats(base)

    if days <= 0 or not base.exists():
        return {
            "dry_run": dry_run,
            "retention_days": days,
            "removed_dirs": 0,
            "removed_files": 0,
            "freed_bytes": 0,
            "freed_mb": 0.0,
            "protected_dirs": 0,
            "before_mb": before["total_mb"],
            "after_mb": before["total_mb"],
        }

    protected_item_dirs, protected_run_dirs = _resolve_protected_dirs(
        db.list_protected_image_paths(),
        base,
    )
    cutoff = time.time() - (days * 86400)

    removed_dirs = 0
    removed_files = 0
    freed_bytes = 0

    for run_dir in sorted(base.iterdir()):
        if not run_dir.is_dir():
            continue
        run_resolved = run_dir.resolve()
        sub_dirs = [child for child in run_dir.iterdir() if child.is_dir()]
        kept_sub_dirs = 0

        for item_dir in sub_dirs:
            item_resolved = item_dir.resolve()
            if item_resolved in protected_item_dirs:
                kept_sub_dirs += 1
                continue
            if _latest_mtime(item_dir) >= cutoff:
                kept_sub_dirs += 1
                continue

            sz, fcnt = _dir_size_and_files(item_dir)
            removed_dirs += 1
            removed_files += fcnt
            freed_bytes += sz
            if not dry_run:
                shutil.rmtree(item_dir, ignore_errors=True)

        if (
            run_dir.name != "synced"
            and kept_sub_dirs == 0
            and run_resolved not in protected_run_dirs
            and _latest_mtime(run_dir) < cutoff
        ):
            # Count any remaining top-level report files inside this expired run directory
            top_files = [f for f in run_dir.iterdir() if f.is_file()]
            for f in top_files:
                removed_files += 1
                try:
                    freed_bytes += f.stat().st_size
                except OSError:
                    pass
            removed_dirs += 1
            if not dry_run:
                shutil.rmtree(run_dir, ignore_errors=True)

    after_mb = (
        round(max(0, before["total_bytes"] - freed_bytes) / (1024 * 1024), 2)
        if dry_run
        else get_candidates_storage_stats(base)["total_mb"]
    )
    return {
        "dry_run": dry_run,
        "retention_days": days,
        "removed_dirs": removed_dirs,
        "removed_files": removed_files,
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
        "protected_dirs": len(protected_item_dirs),
        "before_mb": before["total_mb"],
        "after_mb": after_mb,
    }
