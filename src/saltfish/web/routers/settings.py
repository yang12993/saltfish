"""Notification (WeCom / Toast) and config.yaml runtime settings endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from saltfish.cleanup import cleanup_old_candidates, get_candidates_storage_stats
from saltfish.config import (
    clear_wecom_bot_url,
    load_config,
    load_wecom_bot_url,
    mask_webhook_url,
    save_config_sections,
    save_wecom_bot_url,
)
from saltfish.db import Database
from saltfish.notifier import is_valid_http_url, send_wecom_bot
from saltfish.ocr_inspector import get_ocr_runtime_info
from saltfish.web.auth import require_auth

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_auth)])


def _serialize_settings(root_dir: Path) -> dict[str, Any]:
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    wecom_url, wecom_source = load_wecom_bot_url(app_config)
    db = Database(app_config.storage.db_path)
    last_sold_prune_at = db.get_maintenance_state("last_sold_prune_at")
    return {
        "accounts": {
            "strategy": app_config.accounts.strategy,
            "cooldown_sec": app_config.accounts.cooldown_sec,
        },
        "scraping": {
            "max_pages_per_task": app_config.scraping.max_pages_per_task,
            "adaptive_extra_pages": app_config.scraping.adaptive_extra_pages,
            "adaptive_page_new_ratio": app_config.scraping.adaptive_page_new_ratio,
            "recheck_price_drops": app_config.scraping.recheck_price_drops,
            "max_detail_per_task": app_config.scraping.max_detail_per_task,
            "high_value_burst_extra": app_config.scraping.high_value_burst_extra,
            "max_detail_requests_per_task": app_config.scraping.max_detail_requests_per_task,
            "max_images_per_item": app_config.scraping.max_images_per_item,
            "delay_min_sec": app_config.scraping.delay_min_sec,
            "delay_max_sec": app_config.scraping.delay_max_sec,
            "sort_by": app_config.scraping.sort_by,
            "fetch_seller_profile": app_config.scraping.fetch_seller_profile,
            "seller_profile_ttl_sec": app_config.scraping.seller_profile_ttl_sec,
            "price_history_days": app_config.scraping.price_history_days,
        },
        "guard": {
            "failure_threshold": app_config.guard.failure_threshold,
            "pause_seconds": app_config.guard.pause_seconds,
        },
        "notification": {
            "windows_toast": app_config.notification.windows_toast,
            "pcurl_to_mobile": app_config.notification.pcurl_to_mobile,
            "no_proxy": app_config.notification.no_proxy,
            "wecom_scripts_mode": app_config.notification.wecom_scripts_mode,
            "verify_available_before_notify": app_config.notification.verify_available_before_notify,
            "min_notify_score": app_config.notification.min_notify_score,
            "wecom_bound": bool(wecom_url),
            "wecom_source": wecom_source,
            "wecom_masked_url": mask_webhook_url(wecom_url),
        },
        "browser": {
            "start_minimized": app_config.browser.start_minimized,
            "navigation_timeout_ms": app_config.browser.navigation_timeout_ms,
            "no_proxy": app_config.browser.no_proxy,
        },
        "storage": {
            "candidate_retention_days": app_config.storage.candidate_retention_days,
            **get_candidates_storage_stats(app_config.storage.candidates_dir),
        },
        "ocr": {
            "enabled": app_config.ocr.enabled,
            "auto_filter_hard_defects": app_config.ocr.auto_filter_hard_defects,
            "strict_camera_defect": app_config.ocr.strict_camera_defect,
            "max_images_to_scan": app_config.ocr.max_images_to_scan,
            "device": app_config.ocr.device,
            "preprocess_images": app_config.ocr.preprocess_images,
            "runtime": get_ocr_runtime_info(),
        },
        "maintenance": {
            "auto_prune_sold_on_scan": app_config.maintenance.auto_prune_sold_on_scan,
            "sold_check_interval_hours": app_config.maintenance.sold_check_interval_hours,
            "sold_check_batch_size": app_config.maintenance.sold_check_batch_size,
            "cleanup_expired_images": app_config.maintenance.cleanup_expired_images,
            "last_sold_prune_at": last_sold_prune_at,
        },
    }


class SettingsUpdatePayload(BaseModel):
    accounts: dict[str, Any] | None = None
    scraping: dict[str, Any] | None = None
    guard: dict[str, Any] | None = None
    notification: dict[str, Any] | None = None
    browser: dict[str, Any] | None = None
    storage: dict[str, Any] | None = None
    ocr: dict[str, Any] | None = None
    maintenance: dict[str, Any] | None = None


class CleanupCachePayload(BaseModel):
    days: int | None = None
    dry_run: bool = False


class WeComBindPayload(BaseModel):
    url: str
    test: bool = True


@router.get("")
def get_settings(request: Request) -> dict[str, Any]:
    return _serialize_settings(request.app.state.root_dir)


@router.put("")
def update_settings(payload: SettingsUpdatePayload, request: Request) -> dict[str, Any]:
    root_dir: Path = request.app.state.root_dir
    updates = {
        k: v
        for k, v in payload.model_dump(exclude_none=True).items()
        if isinstance(v, dict)
    }
    try:
        save_config_sections(root_dir / "config.yaml", updates, root_dir=root_dir)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"ok": True, "settings": _serialize_settings(root_dir)}


@router.post("/wecom/bind")
def bind_wecom(payload: WeComBindPayload, request: Request) -> dict[str, Any]:
    root_dir: Path = request.app.state.root_dir
    raw_url = payload.url.strip()
    if not is_valid_http_url(raw_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="无效的 Webhook 地址，需要以 https:// 或 http:// 开头。",
        )
    save_wecom_bot_url(root_dir, raw_url)
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    test_result = None
    if payload.test:
        test_result = send_wecom_bot(
            raw_url,
            "Saltfish 企业微信绑定成功",
            "来自本地管理端的绑定测试：后续推荐好物与风控告警将同步推送到本群。",
            alert=True,
            pcurl_to_mobile=app_config.notification.pcurl_to_mobile,
            no_proxy=app_config.notification.no_proxy,
        )
    return {
        "ok": True if test_result is None else bool(test_result.get("ok")),
        "masked_url": mask_webhook_url(raw_url),
        "test_result": test_result,
    }


@router.post("/wecom/test")
def test_wecom(request: Request) -> dict[str, Any]:
    root_dir: Path = request.app.state.root_dir
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    wecom_url, source = load_wecom_bot_url(app_config)
    if not wecom_url:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="尚未绑定企业微信 Webhook。")
    res = send_wecom_bot(
        wecom_url,
        "Saltfish 企业微信连通性测试",
        f"通道正常（来源：{source}），当前话术模式：{app_config.notification.wecom_scripts_mode}。",
        alert=True,
        pcurl_to_mobile=app_config.notification.pcurl_to_mobile,
        no_proxy=app_config.notification.no_proxy,
    )
    return res


@router.delete("/wecom")
def unbind_wecom(request: Request) -> dict[str, Any]:
    removed = clear_wecom_bot_url(request.app.state.root_dir)
    return {"ok": True, "removed": removed}


@router.post("/cleanup-cache")
def cleanup_cache_endpoint(payload: CleanupCachePayload, request: Request) -> dict[str, Any]:
    root_dir: Path = request.app.state.root_dir
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    db = Database(app_config.storage.db_path)
    result = cleanup_old_candidates(
        app_config,
        db,
        retention_days=payload.days,
        dry_run=payload.dry_run,
    )
    return {
        "ok": True,
        "result": result,
        "storage": {
            "candidate_retention_days": app_config.storage.candidate_retention_days,
            **get_candidates_storage_stats(app_config.storage.candidates_dir),
        },
    }
