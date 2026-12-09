"""User portal deals endpoints (recommended items, scripts, follow-up workflow, safe image serving)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from saltfish.config import AppConfig, load_config, load_watchlist
from saltfish.db import Database, VALID_FOLLOWUP_STATUSES
from saltfish.notifier import clean_desktop_link, convert_goofish_link
from saltfish.ocr_inspector import analyze_item_images_ocr
from saltfish.scraper import _download_images, summarize_seller_profile
from saltfish.sold_pruner import release_expired_item_images
from saltfish.web.auth import require_auth
from saltfish.web.scan_runner import ScanAlreadyRunningError, ScanRunner

router = APIRouter(prefix="/api", tags=["deals"], dependencies=[Depends(require_auth)])

_RECOMMENDED_STATUSES = ["notified", "approved"]


def _runtime(request: Request) -> tuple[Path, AppConfig, Database]:
    root_dir: Path = request.app.state.root_dir
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    db = Database(app_config.storage.db_path)
    return root_dir, app_config, db


def resolve_local_image_paths(local_images: list[str], candidates_dir: Path) -> list[str]:
    """Resolve stored image paths safely inside candidates_dir (supports Windows/Linux cross-OS paths)."""
    base = candidates_dir.resolve()
    resolved_paths: list[str] = []
    seen: set[str] = set()
    for raw in local_images or []:
        if not raw:
            continue
        raw_str = str(raw).strip()
        candidate_paths: list[Path] = []
        p = Path(raw_str)
        if p.is_absolute():
            candidate_paths.append(p)
        else:
            candidate_paths.append(base / p)

        norm = raw_str.replace("\\", "/")
        lower = norm.lower()
        marker = "/candidates/"
        idx = lower.rfind(marker)
        if idx != -1:
            tail = norm[idx + len(marker) :].lstrip("/")
            if tail:
                candidate_paths.append(base / tail)

        for cand in candidate_paths:
            try:
                resolved = cand.resolve()
                if resolved.is_file() and resolved.is_relative_to(base):
                    key = str(resolved)
                    if key not in seen:
                        seen.add(key)
                        resolved_paths.append(key)
                    break
            except Exception:
                continue
    return resolved_paths


def _to_image_urls(local_images: list[str], candidates_dir: Path) -> list[str]:
    base = candidates_dir.resolve()
    urls: list[str] = []
    for path_str in resolve_local_image_paths(local_images, base):
        rel = Path(path_str).relative_to(base).as_posix()
        urls.append(f"/api/images/{quote(rel, safe='/')}")
    return urls


def _enrich_deal(row: dict[str, Any], candidates_dir: Path, *, include_heavy: bool = False) -> dict[str, Any]:
    item_url = str(row.get("item_url") or "")
    seller_profile = row.get("seller_profile") or {}
    market = row.get("market") or {}
    detail = row.get("detail") or {}

    image_urls = _to_image_urls(row.get("local_images") or [], candidates_dir)
    raw_images = [
        str(u).strip()
        for u in (detail.get("images") or detail.get("image_urls") or [])
        if str(u).strip()
    ]
    total_image_count = max(len(raw_images), len(image_urls))
    cached_image_count = len(image_urls)
    sp_summary = summarize_seller_profile(seller_profile)
    seller_stats = {
        "total_sampled": sp_summary["total_sampled"],
        "selling_count": sp_summary["selling_count"],
        "sold_count": sp_summary["sold_count"],
        "digital_selling_count": sp_summary["digital_selling_count"],
        "digital_sold_count": sp_summary["digital_sold_count"],
        "negative_rating_count": sp_summary["negative_rating_count"],
    }

    out: dict[str, Any] = {
        "item_id": row.get("item_id", ""),
        "task_id": row.get("task_id", ""),
        "title": row.get("title", ""),
        "price": row.get("price"),
        "price_raw": row.get("price_raw", ""),
        "city": row.get("city", ""),
        "seller_id": row.get("seller_id", ""),
        "seller_nick": row.get("seller_nick", ""),
        "seller_tags": row.get("seller_tags") or [],
        "item_url": item_url,
        "desktop_url": clean_desktop_link(item_url),
        "mobile_url": convert_goofish_link(item_url),
        "cover_url": row.get("cover_url", ""),
        "image_urls": image_urls,
        "total_image_count": total_image_count,
        "cached_image_count": cached_image_count,
        "status": row.get("status", ""),
        "filter_reason": row.get("filter_reason", ""),
        "agent_reason": row.get("agent_reason", ""),
        "agent_score": row.get("agent_score"),
        "inquiry_script": row.get("inquiry_script", ""),
        "bargain_script": row.get("bargain_script", ""),
        "followup_status": row.get("followup_status") or "to_contact",
        "user_note": row.get("user_note", ""),
        "first_seen_at": row.get("first_seen_at", ""),
        "last_seen_at": row.get("last_seen_at", ""),
        "notified_at": row.get("notified_at", ""),
        "market_summary": {
            "baseline_median": market.get("baseline_median"),
            "diff_vs_median_pct": market.get("diff_vs_median_pct"),
            "position_label": market.get("position_label", ""),
            "current": market.get("current") or {},
            "history": market.get("history") or {},
        },
        "seller_summary": {
            "head": seller_profile.get("head") or {},
            "reputation": seller_profile.get("reputation") or {},
            "stats": seller_stats,
            "items": (seller_profile.get("items") or [])[: (20 if include_heavy else 6)],
            "ratings": (seller_profile.get("ratings") or [])[: (12 if include_heavy else 0)],
        },
        "ocr_summary": row.get("ocr_summary") or {},
    }
    if include_heavy:
        out["detail"] = {
            "desc": detail.get("description") or detail.get("desc") or "",
            "publish_time": detail.get("publish_time", ""),
            "want_count": detail.get("want_count", 0),
            "image_urls": raw_images,
        }
    return out


class FollowupPatch(BaseModel):
    followup_status: str | None = None
    user_note: str | None = None


class BlacklistSellerPayload(BaseModel):
    reason: str = "前端标记异常或职业商家"
    dismiss_items: bool = True


class ManualMarkPayload(BaseModel):
    decision: str
    reason: str
    score: int | None = None


@router.get("/deals")
def list_deals(
    request: Request,
    status_filter: str = Query("recommended", alias="status"),
    task_id: str | None = None,
    followup_status: str | None = None,
    q: str = "",
    sort: str = "latest",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    root_dir, app_config, db = _runtime(request)
    if status_filter == "recommended":
        statuses: list[str] | None = list(_RECOMMENDED_STATUSES)
    elif status_filter == "all":
        statuses = None
    else:
        statuses = [s.strip() for s in status_filter.split(",") if s.strip()]

    exclude_followups: list[str] | None = None
    effective_followup: str | None = followup_status or None
    if effective_followup == "active":
        effective_followup = None
        exclude_followups = ["expired", "dismissed"]

    rows, total = db.list_items(
        statuses=statuses,
        task_id=task_id or None,
        followup_status=effective_followup,
        exclude_followup_statuses=exclude_followups,
        search=q,
        sort_by=sort if sort in ("latest", "score") else "latest",
        limit=limit,
        offset=offset,
    )
    items = [_enrich_deal(r, app_config.storage.candidates_dir, include_heavy=False) for r in rows]

    try:
        tasks = [
            {"id": t.id, "name": t.name, "keyword": t.keyword, "enabled": t.enabled}
            for t in load_watchlist(root_dir / "watchlist.yaml")
        ]
    except Exception:
        tasks = []

    return {
        "items": items,
        "total": total,
        "counts": db.get_deal_counts(task_id=task_id or None),
        "tasks": tasks,
        "followup_statuses": list(VALID_FOLLOWUP_STATUSES),
    }


@router.get("/deals/{item_id}")
def get_deal(item_id: str, request: Request, task_id: str | None = None) -> dict[str, Any]:
    _, app_config, db = _runtime(request)
    row = db.get_item(item_id, task_id=task_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该商品记录。")
    deal = _enrich_deal(row, app_config.storage.candidates_dir, include_heavy=True)
    blacklisted, bl_reason = db.is_blacklisted(
        item_id=row.get("item_id"),
        seller_id=row.get("seller_id"),
        seller_nick=row.get("seller_nick"),
    )
    deal["is_blacklisted"] = blacklisted
    deal["blacklist_reason"] = bl_reason
    return deal


@router.patch("/deals/{item_id}/followup")
def patch_followup(
    item_id: str,
    payload: FollowupPatch,
    request: Request,
    task_id: str | None = None,
) -> dict[str, Any]:
    _, _, db = _runtime(request)
    try:
        updated = db.update_followup(
            item_id,
            followup_status=payload.followup_status,
            user_note=payload.user_note,
            task_id=task_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if updated == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到对应商品或无需更新。")
    row = db.get_item(item_id, task_id=task_id)
    return {
        "ok": True,
        "followup_status": row["followup_status"] if row else payload.followup_status,
        "user_note": row["user_note"] if row else payload.user_note,
    }


@router.post("/deals/{item_id}/blacklist-seller")
def blacklist_deal_seller(
    item_id: str,
    payload: BlacklistSellerPayload,
    request: Request,
    task_id: str | None = None,
) -> dict[str, Any]:
    _, _, db = _runtime(request)
    row = db.get_item(item_id, task_id=task_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到对应商品。")

    seller_id = str(row.get("seller_id") or "").strip()
    seller_nick = str(row.get("seller_nick") or "").strip()
    target_val = seller_id or seller_nick
    if not target_val:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该商品缺少卖家 ID 与昵称，请按商品 ID 手动拉黑。",
        )

    db.add_blacklist("seller", target_val, reason=payload.reason or "手动拉黑卖家")
    dismissed_count = 0
    if payload.dismiss_items:
        dismissed_count = db.dismiss_items_by_seller(seller_id=seller_id, seller_nick=seller_nick)
    return {
        "ok": True,
        "blacklisted_value": target_val,
        "dismissed_count": dismissed_count,
    }


@router.post("/deals/{item_id}/mark")
def mark_deal(
    item_id: str,
    payload: ManualMarkPayload,
    request: Request,
    task_id: str | None = None,
) -> dict[str, Any]:
    _, _, db = _runtime(request)
    try:
        updated = db.mark_decision(
            item_id,
            payload.decision,
            payload.reason,
            score=payload.score,
            task_id=task_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if updated == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到对应商品。")
    return {"ok": True, "updated": updated}


@router.post("/deals/{item_id}/check-availability")
def check_deal_availability(
    item_id: str,
    request: Request,
    task_id: str | None = None,
) -> dict[str, Any]:
    _, app_config, db = _runtime(request)
    row = db.get_item(item_id, task_id=task_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到对应商品。")

    runner: ScanRunner = request.app.state.scan_runner
    target_url = str(row.get("item_url") or f"https://www.goofish.com/item?id={item_id}")
    try:
        live = runner.check_item_availability(item_id, target_url)
    except ScanAlreadyRunningError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    followup_status = row.get("followup_status") or "to_contact"
    if live.get("checked"):
        is_avail = bool(live.get("available", True))
        db.record_availability_check(
            item_id,
            available=is_avail,
            reason=str(live.get("reason") or ""),
            task_id=row.get("task_id") or task_id,
        )
        if not is_avail:
            followup_status = "expired"
            if app_config.maintenance.cleanup_expired_images:
                release_expired_item_images(app_config, db, row, dry_run=False)

    return {
        "checked": bool(live.get("checked")),
        "available": bool(live.get("available", True)),
        "item_status": live.get("item_status"),
        "item_status_str": str(live.get("item_status_str") or ""),
        "reason": str(live.get("reason") or ""),
        "followup_status": followup_status,
    }


@router.post("/deals/{item_id}/sync-images")
def sync_deal_images(
    item_id: str,
    request: Request,
    task_id: str | None = None,
) -> dict[str, Any]:
    _, app_config, db = _runtime(request)
    row = db.get_item(item_id, task_id=task_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到对应商品。")

    detail = row.get("detail") or {}
    raw_urls = [
        str(u).strip()
        for u in (detail.get("images") or detail.get("image_urls") or [])
        if str(u).strip()
    ]
    if not raw_urls and row.get("cover_url"):
        raw_urls = [str(row["cover_url"]).strip()]
    if not raw_urls:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该商品记录缺少原始图片链接。")

    dest_dir = app_config.storage.candidates_dir / "synced" / str(item_id)
    saved = _download_images(
        raw_urls,
        dest_dir,
        max(9, len(raw_urls)),
        no_proxy=app_config.browser.no_proxy,
    )
    if not saved:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="图片补拉失败，原图可能已过期或当前网络访问受限。",
        )

    db.update_local_images(item_id, saved, task_id=row.get("task_id") or task_id)
    image_urls = _to_image_urls(saved, app_config.storage.candidates_dir)
    return {
        "ok": True,
        "image_urls": image_urls,
        "cached_image_count": len(image_urls),
        "total_image_count": max(len(raw_urls), len(image_urls)),
    }


@router.post("/deals/{item_id}/run-ocr")
def run_deal_ocr(
    item_id: str,
    request: Request,
    task_id: str | None = None,
) -> dict[str, Any]:
    root_dir, app_config, db = _runtime(request)
    row = db.get_item(item_id, task_id=task_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到对应商品。")

    resolved_imgs = resolve_local_image_paths(row.get("local_images") or [], app_config.storage.candidates_dir)
    if not resolved_imgs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="本地暂无已缓存的实拍图，请先点击「补拉全部实拍图」后再执行 OCR 识别。",
        )

    profile = "apple_phone"
    ex_words: list[str] = []
    try:
        for t in load_watchlist(root_dir / "watchlist.yaml"):
            if t.id == row.get("task_id"):
                if t.ocr_profile:
                    profile = t.ocr_profile
                ex_words = list(t.exclude_words)
                break
    except Exception:
        pass

    ocr_summary = analyze_item_images_ocr(
        resolved_imgs,
        ocr_profile=profile,
        task_exclude_words=ex_words,
        auto_filter_hard_defects=False,
        strict_camera_defect=app_config.ocr.strict_camera_defect,
        max_images=max(app_config.ocr.max_images_to_scan, len(resolved_imgs)),
        device=app_config.ocr.device,
        preprocess_images=app_config.ocr.preprocess_images,
    )
    if not ocr_summary.get("engine_available", True):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="本地 OCR 引擎（rapidocr / onnxruntime）未就绪，请检查依赖安装。",
        )

    db.update_ocr_summary(item_id, ocr_summary, task_id=row.get("task_id") or task_id)
    return {"ok": True, "ocr_summary": ocr_summary}


@router.get("/images/{rel_path:path}")
def serve_candidate_image(rel_path: str, request: Request) -> FileResponse:
    _, app_config, _ = _runtime(request)
    base = app_config.storage.candidates_dir.resolve()
    target = (base / rel_path).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片不存在或无权访问。")
    return FileResponse(target)
