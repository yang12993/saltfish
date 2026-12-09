"""Two-stage Xianyu scraping funnel with UI filters, pagination, seller profiles, market stats, and FailureGuard."""

from __future__ import annotations

import json
import random
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from saltfish.accounts import load_cookies_from_state_file, resolve_session_plan
from saltfish.browser import CDPClient, check_page_gate, open_chrome_cdp
from saltfish.config import AppConfig, WatchTask
from saltfish.db import Database
from saltfish.filters import (
    apply_detail_filters,
    apply_hard_filters,
    evaluate_keyword_rules,
    parse_price,
)
from saltfish.guard import FailureGuard, compute_state_fingerprint
from saltfish.market import build_market_reference, rank_stage1_candidates
from saltfish.notifier import clean_desktop_link
from saltfish.ocr_inspector import analyze_item_images_ocr
from saltfish.parser import (
    calculate_reputation,
    detect_mtop_block,
    evaluate_item_availability,
    extract_detail_info,
    extract_search_items,
    normalize_url,
    parse_user_head,
    parse_user_items,
    parse_user_ratings,
)

_ITEM_ID_RE = re.compile(r"[?&]id=(\d+)")
_IMAGE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _human_delay(min_sec: float, max_sec: float, cdp: CDPClient) -> None:
    delay_sec = random.uniform(min_sec, max_sec)
    if delay_sec > 0:
        cdp.drain_events(delay_sec)


def _dom_search_fallback(cdp: CDPClient) -> list[dict[str, Any]]:
    """Fallback DOM extractor for SSR/DOM search cards when MTOP resultList is empty."""
    raw_cards = cdp.evaluate(
        """(() => {
            const links = Array.from(document.querySelectorAll('a[href*="/item?id="], a[href*="item?id="]'));
            return links.map(a => {
                const titleEl = a.querySelector('[class^="row1-wrap-title"]') || a.querySelector('[class^="main-title"]');
                const priceEl = a.querySelector('[class^="row3-wrap-price"]');
                const sellerEl = a.querySelector('[class^="row4-wrap-seller"]') || a.querySelector('[class^="seller-text"]');
                const img = a.querySelector('img[class^="feeds-image"]') || a.querySelector('img');
                return {
                    href: a.href || '',
                    attr_title: (a.getAttribute('title') || '').trim(),
                    ssr_title: titleEl ? (titleEl.innerText || '').trim() : '',
                    ssr_price: priceEl ? (priceEl.innerText || '').replace(/\\s+/g, '') : '',
                    ssr_seller: sellerEl ? (sellerEl.innerText || '').trim() : '',
                    text: (a.innerText || '').trim(),
                    img: img ? (img.getAttribute('src') || img.src || '') : ''
                };
            });
        })()"""
    )
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for card in raw_cards or []:
        match = _ITEM_ID_RE.search(card.get("href", ""))
        if not match:
            continue
        item_id = match.group(1)
        if item_id in seen:
            continue
        seen.add(item_id)

        lines = [line.strip() for line in (card.get("text") or "").splitlines() if line.strip()]
        title = (
            card.get("attr_title")
            or card.get("ssr_title")
            or (lines[0] if lines else "")
        ).strip()

        price_raw = str(card.get("ssr_price") or "").strip()
        if not price_raw:
            for line in lines[1:]:
                if "¥" in line or "￥" in line or re.match(r"^\d+(\.\d+)?$", line):
                    price_raw = line
                    break

        seller_lines = [line.strip() for line in (card.get("ssr_seller") or "").splitlines() if line.strip()]
        seller_nick = seller_lines[0][:40] if seller_lines else ""
        city = seller_lines[1][:20] if len(seller_lines) > 1 else ""
        if not city:
            for line in lines[1:]:
                if len(line) <= 10 and "人想要" not in line and "¥" not in line and "￥" not in line:
                    city = line
                    break

        seller_joined = " ".join(seller_lines) + " " + (card.get("text") or "")
        tags = [tag for tag in ("包邮", "验货宝") if tag in seller_joined]

        items.append(
            {
                "item_id": item_id,
                "title": title,
                "price": parse_price(price_raw),
                "price_raw": price_raw,
                "ori_price": "",
                "city": city,
                "seller_id": "",
                "seller_nick": seller_nick,
                "seller_tags": tags,
                "publish_time": "",
                "want_count": 0,
                "cover_url": normalize_url(card.get("img", "")),
                "item_url": f"https://www.goofish.com/item?id={item_id}",
            }
        )
    return items


def _dom_detail_fallback(cdp: CDPClient, fallback_item: dict[str, Any]) -> dict[str, Any]:
    """Fallback DOM extractor for item detail pages."""
    dom_data = cdp.evaluate(
        """(() => {
            const imgs = Array.from(document.querySelectorAll('img'))
                .map(img => img.src || '')
                .filter(src => src && src.includes('alicdn.com') && !src.includes('avatar'));
            const mainEl = document.querySelector('main') || document.body;
            const text = mainEl ? (mainEl.innerText || '').trim() : '';
            return { imgs: Array.from(new Set(imgs)), text };
        })()"""
    )
    merged = dict(fallback_item)
    text = (dom_data or {}).get("text", "")
    merged["description"] = text[:2000]
    imgs = [normalize_url(u) for u in ((dom_data or {}).get("imgs") or [])]
    if not imgs and fallback_item.get("cover_url"):
        imgs = [fallback_item["cover_url"]]
    merged["images"] = imgs
    merged.setdefault("seller_id", "")
    merged.setdefault("seller_credit", "")
    merged.setdefault("seller_reg_duration", "")
    merged.setdefault("seller_item_count", "")
    merged.setdefault("view_count", 0)
    is_avail, unavail_reason = evaluate_item_availability(dom_text=text)
    merged["item_status"] = None
    merged["item_status_str"] = ""
    merged["is_available"] = is_avail
    merged["unavailable_reason"] = "" if is_avail else unavail_reason
    return merged


def _dismiss_ad_modal(cdp: CDPClient) -> None:
    cdp.evaluate(
        """(() => {
            const btn = document.querySelector("div[class*='closeIconBg']");
            if (btn && btn.offsetParent !== null) {
                btn.click();
                return true;
            }
            return false;
        })()"""
    )


def _click_exact_visible_text(cdp: CDPClient, label: str) -> bool:
    clicked = cdp.evaluate(
        f"""(() => {{
            const target = {json.dumps(label, ensure_ascii=False)};
            const nodes = Array.from(document.querySelectorAll('span, div, a, button'));
            const match = nodes.find(el => (el.innerText || '').trim() === target && el.offsetParent !== null);
            if (match) {{
                match.click();
                return true;
            }}
            return false;
        }})()"""
    )
    return bool(clicked)


def _apply_region_filter(cdp: CDPClient, region: str) -> bool:
    parts = [p.strip() for p in region.split("/") if p.strip()]
    if not parts:
        return False
    if not _click_exact_visible_text(cdp, "区域"):
        return False
    cdp.drain_events(1.5)

    for idx, part in enumerate(parts[:3]):
        clicked_opt = cdp.evaluate(
            f"""(() => {{
                const wrap = document.querySelector("[class*='areaWrap']");
                if (!wrap) return false;
                const cols = Array.from(wrap.children);
                const col = cols[{idx}];
                if (!col) return false;
                const opts = Array.from(col.querySelectorAll("[class*='provItem']"));
                const match = opts.find(el => (el.innerText || '').trim() === {json.dumps(part, ensure_ascii=False)});
                if (match) {{
                    match.click();
                    return true;
                }}
                return false;
            }})()"""
        )
        if not clicked_opt:
            return False
        cdp.drain_events(1.2)

    submitted = cdp.evaluate(
        """(() => {
            const btns = Array.from(document.querySelectorAll("[class*='searchBtn']"));
            const btn = btns.reverse().find(el => /查看(?:\\d+|999\\+)件宝贝/.test((el.innerText || '').trim()));
            if (btn) {
                btn.click();
                return true;
            }
            return false;
        })()"""
    )
    return bool(submitted)


def _apply_price_inputs(cdp: CDPClient, min_price: float | None, max_price: float | None) -> bool:
    if min_price is None and max_price is None:
        return False
    min_str = str(int(min_price)) if min_price is not None and min_price.is_integer() else (str(min_price) if min_price is not None else "")
    max_str = str(int(max_price)) if max_price is not None and max_price.is_integer() else (str(max_price) if max_price is not None else "")
    applied = cdp.evaluate(
        f"""(() => {{
            const box = document.querySelector('div[class*="search-price-input-container"]');
            if (!box || box.offsetParent === null) return false;
            const inputs = Array.from(box.querySelectorAll('input[placeholder*="¥"], input'));
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
            const fill = (inp, val) => {{
                if (!inp || !val) return;
                inp.focus();
                setter.call(inp, val);
                inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }};
            fill(inputs[0], {json.dumps(min_str)});
            fill(inputs[1], {json.dumps(max_str)});
            const confirmBtn = Array.from(document.querySelectorAll('button, span, div'))
                .find(el => (el.innerText || '').trim() === '确定' && el.offsetParent !== null);
            if (confirmBtn) {{
                confirmBtn.click();
                return true;
            }}
            if (inputs[1]) inputs[1].dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Tab', bubbles: true }}));
            return true;
        }})()"""
    )
    return bool(applied)


def _advance_next_page(cdp: CDPClient) -> bool:
    clicked = cdp.evaluate(
        """(() => {
            const buttons = Array.from(document.querySelectorAll("button[class*='search-pagination-arrow-container']"));
            const nextBtn = buttons.find(btn => !btn.disabled && btn.querySelector("[class*='search-pagination-arrow-right']"));
            if (nextBtn) {
                nextBtn.scrollIntoView({ block: 'center' });
                nextBtn.click();
                return true;
            }
            return false;
        })()"""
    )
    return bool(clicked)


def _scrape_seller_profile(cdp: CDPClient, seller_id: str) -> dict[str, Any]:
    """Visit seller personal page to collect head summary, item list, and reputation."""
    cdp.start_capture(
        ("mtop.idle.web.user.page.head", "mtop.idle.web.xyh.item.list", "mtop.idle.web.trade.rate.list")
    )
    cdp.navigate(f"https://www.goofish.com/personal?userId={quote(seller_id)}", wait_sec=3.0)

    # Gentle single scroll to load item list
    cdp.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.6)")
    cdp.drain_events(2.0)

    # Click ratings tab if visible
    clicked_rate = _click_exact_visible_text(cdp, "信用及评价")
    if clicked_rate:
        cdp.drain_events(2.5)

    payloads = cdp.collect_captured_json()
    profile: dict[str, Any] = {
        "seller_id": seller_id,
        "head": {},
        "items": [],
        "ratings": [],
        "reputation": {},
    }
    item_cards: list[dict[str, Any]] = []
    rate_cards: list[dict[str, Any]] = []

    for payload in payloads:
        api_name = str(payload.get("api") or "")
        data = payload.get("data") or {}
        if "user.page.head" in api_name or ("module" in data and "base" in (data.get("module") or {})):
            profile["head"] = parse_user_head(payload)
        elif "xyh.item.list" in api_name:
            item_cards.extend(data.get("cardList") or [])
        elif "trade.rate.list" in api_name:
            rate_cards.extend(data.get("cardList") or [])

    if item_cards:
        profile["items"] = parse_user_items(item_cards[:15])
    if rate_cards:
        profile["ratings"] = parse_user_ratings(rate_cards[:15])
        profile["reputation"] = calculate_reputation(rate_cards)
    return profile


_DIGITAL_ITEM_KEYWORDS = (
    "iphone",
    "苹果",
    "se2",
    "se3",
    "手机",
    "小米",
    "红米",
    "华为",
    "荣耀",
    "oppo",
    "vivo",
    "一加",
    "三星",
    "ipad",
    "airpods",
    "macbook",
    "数码",
)


def summarize_seller_profile(sp: dict[str, Any] | None) -> dict[str, Any]:
    """Produce structured selling/sold breakdown, digital-device counts, and non-positive ratings."""
    profile = sp if isinstance(sp, dict) else {}
    raw_items = [it for it in (profile.get("items") or []) if isinstance(it, dict)]
    raw_ratings = [rt for rt in (profile.get("ratings") or []) if isinstance(rt, dict)]

    selling_items: list[dict[str, Any]] = []
    sold_items: list[dict[str, Any]] = []
    digital_selling = 0
    digital_sold = 0

    for it in raw_items:
        title_lower = str(it.get("title") or "").lower()
        is_digital = any(k in title_lower for k in _DIGITAL_ITEM_KEYWORDS)
        if str(it.get("status") or "") == "已售":
            sold_items.append(it)
            if is_digital:
                digital_sold += 1
        else:
            selling_items.append(it)
            if is_digital:
                digital_selling += 1

    negative_ratings: list[dict[str, Any]] = []
    positive_ratings: list[dict[str, Any]] = []
    for rt in raw_ratings:
        rate_text = str(rt.get("rate_text") or "")
        if "差评" in rate_text or "中评" in rate_text:
            negative_ratings.append(rt)
        else:
            positive_ratings.append(rt)

    return {
        "total_sampled": len(raw_items),
        "selling_count": len(selling_items),
        "sold_count": len(sold_items),
        "digital_selling_count": digital_selling,
        "digital_sold_count": digital_sold,
        "negative_rating_count": len(negative_ratings),
        "selling_items": selling_items,
        "sold_items": sold_items,
        "negative_ratings": negative_ratings,
        "positive_ratings": positive_ratings,
    }


def _select_image_urls(
    image_urls: list[str],
    max_images: int,
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Select primary and fallback (1-based index, url) pairs, balancing head and tail when capped."""
    indexed = [(idx, u) for idx, u in enumerate(image_urls, start=1) if u]
    if max_images <= 0 or not indexed:
        return [], []
    if max_images >= len(indexed):
        return indexed, []

    head_count = (max_images + 1) // 2
    tail_count = max_images - head_count
    head = indexed[:head_count]
    tail = indexed[-tail_count:] if tail_count > 0 else []
    selected_indices = {idx for idx, _ in head} | {idx for idx, _ in tail}
    primary = sorted(head + tail, key=lambda pair: pair[0])
    fallback = [pair for pair in indexed if pair[0] not in selected_indices]
    return primary, fallback


def _download_images(
    image_urls: list[str],
    dest_dir: Path,
    max_images: int,
    *,
    no_proxy: bool = True,
    log_callback: Callable[[str], None] | None = None,
    max_retries: int = 2,
    retry_delay_sec: float = 0.6,
) -> list[str]:
    """Download up to max_images product images with retry and fallback backfill."""
    if max_images <= 0 or not image_urls:
        return []
    primary, fallback = _select_image_urls(image_urls, max_images)
    if not primary:
        return []

    dest_dir.mkdir(parents=True, exist_ok=True)
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if no_proxy
        else urllib.request.build_opener()
    )
    target_count = min(max_images, len(primary) + len(fallback))
    saved_pairs: list[tuple[int, str]] = []

    def _try_fetch(orig_idx: int, url: str) -> str | None:
        last_err: str = ""
        for attempt in range(max(1, max_retries)):
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": _IMAGE_USER_AGENT,
                        "Referer": "https://www.goofish.com/",
                    },
                )
                with opener.open(req, timeout=15) as resp:
                    if resp.status != 200:
                        last_err = f"HTTP {resp.status}"
                    else:
                        body = resp.read()
                        content_type = (resp.headers.get("Content-Type") or "").lower()
                        if len(body) < 2048:
                            last_err = f"body too small ({len(body)}B)"
                        else:
                            ext = ".png" if "png" in content_type else ".webp" if "webp" in content_type else ".jpg"
                            out_path = dest_dir / f"img_{orig_idx}{ext}"
                            out_path.write_bytes(body)
                            return str(out_path.resolve())
            except Exception as exc:
                last_err = str(exc)
            if attempt + 1 < max(1, max_retries) and retry_delay_sec > 0:
                time.sleep(retry_delay_sec)
        if log_callback is not None:
            try:
                log_callback(f"[image] 下载第 {orig_idx} 张失败 ({last_err}): {url[:80]}")
            except Exception:
                pass
        return None

    for orig_idx, url in primary + fallback:
        if len(saved_pairs) >= target_count:
            break
        path_str = _try_fetch(orig_idx, url)
        if path_str:
            saved_pairs.append((orig_idx, path_str))

    saved_pairs.sort(key=lambda pair: pair[0])
    return [p for _, p in saved_pairs]


def _stage2_slot_decision(
    *,
    candidates_count: int,
    burst_used: int,
    detail_requests: int,
    is_high_value: bool,
    regular_target: int,
    burst_extra: int,
    hard_req_limit: int,
) -> str:
    """Decide whether to crawl Stage-2 detail: 'regular', 'burst', 'overflow', or 'hard_cap'."""
    if detail_requests >= hard_req_limit:
        return "hard_cap"
    if candidates_count < regular_target:
        return "regular"
    if is_high_value and burst_used < burst_extra:
        return "burst"
    return "overflow"


def _write_candidate_reports(
    run_dir: Path,
    run_id: str,
    candidates: list[dict[str, Any]],
    *,
    overflow_items: list[dict[str, Any]] | None = None,
    task_stats: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path]:
    run_dir.mkdir(parents=True, exist_ok=True)
    json_path = run_dir / "candidates.json"
    md_path = run_dir / "candidates.md"

    json_path.write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8")

    overflow_list = overflow_items or []
    burst_total = sum(1 for c in candidates if c.get("is_burst_candidate"))
    summary_line = f"共待审阅候选商品：**{len(candidates)}** 件"
    if burst_total > 0:
        summary_line += f"（含高价值弹性追加 **{burst_total}** 件）"
    if overflow_list:
        summary_line += f"；另有 **{len(overflow_list)}** 件普通初筛商品已留待下轮扫描"
    summary_line += "。"

    lines = [
        f"# Saltfish 候选商品审阅清单 ({run_id})",
        "",
        summary_line,
        "",
    ]
    if task_stats:
        for st in task_stats:
            if st.get("stage1_passed", 0) > 0:
                ocr_part = ""
                if st.get("ocr_scanned_items", 0) > 0:
                    prov = st.get("ocr_provider") or "auto"
                    ocr_part = (
                        f"；OCR 扫描 {st['ocr_scanned_items']} 件"
                        f"（命中验机图 {st.get('ocr_matched_reports', 0)} 件，"
                        f"硬伤拦截 {st.get('ocr_hard_rejected', 0)} 件，引擎 {prov}）"
                    )
                extra_parts: list[str] = []
                if st.get("adaptive_pages_used"):
                    extra_parts.append(f"弹性加翻 +{st['adaptive_pages_used']} 页(共{st.get('pages_fetched', 0)}页)")
                if st.get("price_drop_rechecked"):
                    extra_parts.append(f"降价回捞 {st['price_drop_rechecked']} 件")
                extra_note = f"；{'，'.join(extra_parts)}" if extra_parts else ""
                lines.append(
                    f"- 任务 `{st['task_id']}`：初筛通过 {st['stage1_passed']} 件 → 详查请求 {st['detail_requests']} 次，"
                    f"详情拦截 {st['detail_filtered']} 件，有效候选 {st['candidates']} 件"
                    f"（高价值追加 {st['burst_used']} 件），留待下轮 {st['overflow_count']} 件{extra_note}{ocr_part}。"
                )
        lines.append("")

    for idx, c in enumerate(candidates, start=1):
        market = c.get("market_reference") or {}
        cur_m = market.get("current") or {}
        hist_m = market.get("history") or {}
        diff_pct = market.get("diff_vs_median_pct")
        diff_str = f"{diff_pct:+.1f}%" if isinstance(diff_pct, (int, float)) else "-"

        sp = c.get("seller_profile") or {}
        sp_head = sp.get("head") or {}
        sp_rep = sp.get("reputation") or {}
        sp_items = sp.get("items") or []
        sp_ratings = sp.get("ratings") or []

        burst_tag = " [高价值弹性追加]" if c.get("is_burst_candidate") else ""
        prio_score = c.get("priority_score")
        prio_reasons = c.get("priority_reasons") or []
        prio_line = (
            f"- **初筛价值分**: `{prio_score}`"
            + (f"（{' / '.join(prio_reasons)}）" if prio_reasons else "")
            if prio_score is not None
            else ""
        )

        lines.extend(
            [
                f"## {idx}. [{c['task_name']}]{burst_tag} {c['title']}",
                f"- **Item ID**: `{c['item_id']}` | **Task ID**: `{c['task_id']}` | **决策模式**: `{c.get('decision_mode', 'ai')}`",
                f"- **价格**: {c['price_raw'] or c['price']}（原价: {c.get('ori_price') or '-'}）",
                f"- **城市**: {c['city'] or '未知'} | **发布时间**: {c.get('publish_time') or '-'}",
                f"- **卖家**: {c['seller_nick'] or '未知'} (`{c.get('seller_id') or '-'}`) | 注册时长: {c.get('seller_reg_duration') or '-'} | 信用: {c.get('seller_credit') or '-'} | 标签: {', '.join(c['seller_tags']) or '无'}",
                f"- **想要/浏览**: {c.get('want_count', 0)} / {c.get('view_count', 0)}",
                f"- **商品链接**: {c['item_url']}",
            ]
        )
        if prio_line:
            lines.append(prio_line)
        lines.extend(
            [
                "",
                "### 市场行情定位",
                f"- **定位结论**: {market.get('position_label', '样本不足')}（相对基准中位数 {diff_str}）",
                f"- **本次搜索**: 样本 {cur_m.get('count', 0)} 条 | 最低 {cur_m.get('min')} | P25 {cur_m.get('p25')} | 中位数 {cur_m.get('median')}",
                f"- **近期历史**: 样本 {hist_m.get('count', 0)} 条 | 最低 {hist_m.get('min')} | P25 {hist_m.get('p25')} | 中位数 {hist_m.get('median')}",
                "",
            ]
        )

        if sp_head or sp_rep or sp_items or sp_ratings:
            sp_stats = summarize_seller_profile(sp)
            lines.extend(
                [
                    "### 卖家完整画像（主页与评价）",
                    f"- **简介**: {sp_head.get('introduction') or '无'} | 在售/已售总数: {sp_head.get('item_count') or '-'} | 评价总数: {sp_head.get('rate_count') or '-'}",
                    f"- **卖家信用/买家信用**: {sp_head.get('seller_credit') or '-'} / {sp_head.get('buyer_credit') or '-'}",
                    f"- **卖家好评 / 买家好评**: {sp_rep.get('seller_positive_count', '-')} ({sp_rep.get('seller_positive_rate', '-')}) / {sp_rep.get('buyer_positive_count', '-')} ({sp_rep.get('buyer_positive_rate', '-')})",
                    f"- **主页抽样统计**: 共 {sp_stats['total_sampled']} 件（在售 {sp_stats['selling_count']} / 已售 {sp_stats['sold_count']}），其中手机数码类：在售 {sp_stats['digital_selling_count']} / 已售 {sp_stats['digital_sold_count']} | 中差评: {sp_stats['negative_rating_count']} 条",
                ]
            )
            if sp_stats["selling_items"]:
                selling_sample = "; ".join(
                    f"[在售] {it['title'][:28]} ({it['price']})"
                    for it in sp_stats["selling_items"][:6]
                )
                lines.append(f"- **在售抽样**: {selling_sample}")
            if sp_stats["sold_items"]:
                sold_sample = "; ".join(
                    f"[已售] {it['title'][:28]} ({it['price']})"
                    for it in sp_stats["sold_items"][:8]
                )
                lines.append(f"- **已售抽样**: {sold_sample}")
            if sp_stats["negative_ratings"]:
                neg_sample = "; ".join(
                    f"[{rt['role_tag']}/{rt['rate_text']}] {rt['feedback'][:40]}"
                    for rt in sp_stats["negative_ratings"]
                )
                lines.append(f"- **中差评记录（重点核查）**: {neg_sample}")
            if sp_stats["positive_ratings"]:
                pos_sample = "; ".join(
                    f"[{rt['role_tag']}/{rt['rate_text']}] {rt['feedback'][:30]}"
                    for rt in sp_stats["positive_ratings"][:5]
                )
                lines.append(f"- **近期好评抽样**: {pos_sample}")
            lines.append("")

        if c.get("keyword_verdict"):
            kv = c["keyword_verdict"]
            lines.extend(
                [
                    "### 关键词规则判定",
                    f"- **推荐**: {kv.get('is_recommended')} | **说明**: {kv.get('reason')}",
                    "",
                ]
            )

        ocr_sum = c.get("ocr_summary") or {}
        if ocr_sum.get("matched_reports"):
            rep_labels = ", ".join(
                f"第{r.get('image_index')}张({r.get('report_type')})"
                for r in ocr_sum["matched_reports"]
            )
            batt_str = (
                f"{ocr_sum['battery_health_pct']}%"
                if ocr_sum.get("battery_health_pct") is not None
                else ("疑似已更换" if ocr_sum.get("battery_replaced") else "-")
            )
            prov_tag = f" | **引擎**: `{ocr_sum['provider']}`" if ocr_sum.get("provider") else ""
            lines.extend(
                [
                    "### 本地 OCR 验机/系统截图解析",
                    f"- **命中截图**: {rep_labels} | **结论**: {ocr_sum.get('overall_verdict') or '-'}{prov_tag}",
                    f"- **机型/容量/地区/网络锁**: {ocr_sum.get('model') or '-'} / {ocr_sum.get('capacity') or '-'} / {ocr_sum.get('region') or '-'} / {ocr_sum.get('lock_status') or '-'} | **电池**: {batt_str}",
                ]
            )
            if ocr_sum.get("hard_reject_reasons"):
                lines.append(f"- **硬伤告警**: {'；'.join(ocr_sum['hard_reject_reasons'])}")
            if ocr_sum.get("soft_warnings"):
                lines.append(f"- **风险提示**: {'；'.join(ocr_sum['soft_warnings'])}")
            lines.append("")
        elif ocr_sum.get("scanned_count", 0) > 0:
            prov_str = ocr_sum.get("provider") or "RapidOCR"
            lines.extend(
                [
                    "### 本地 OCR 验机/系统截图解析",
                    f"- **扫描状态**: 已扫描 {ocr_sum['scanned_count']} 张本地图（引擎: `{prov_str}`），未检出爱思/沙漏/关于本机/电池系统截图。",
                    "",
                ]
            )
        elif ocr_sum.get("enabled") and ocr_sum.get("engine_available") is False:
            lines.extend(
                [
                    "### 本地 OCR 验机/系统截图解析",
                    "- **扫描状态**: OCR 引擎未就绪（已安全降级跳过，请检查 rapidocr / onnxruntime 依赖）。",
                    "",
                ]
            )

        local_images = c.get("local_images") or []
        total_images = len(c.get("images") or []) or len(local_images)
        lines.extend(
            [
                "### 选品要求 (`ai_criteria`)",
                c.get("ai_criteria") or "(未设置额外自然语言要求)",
                "",
                "### 商品详情正文",
                c.get("description") or "(无正文描述)",
                "",
                f"### 本地商品图片（共 {total_images} 张原图，已缓存 {len(local_images)} 张；请用 read_file 查看核验外观及末尾爱思/关于本机截图）",
            ]
        )
        if local_images:
            for img_path in local_images:
                lines.append(f"- `{img_path}`")
        else:
            lines.append("- (无本地图片)")
        lines.append("")

    if overflow_list:
        lines.extend(
            [
                "---",
                "",
                f"## 未详查溢出清单（共 {len(overflow_list)} 件，已保持未入库留待下轮自动扫描）",
                "",
                "| 任务 | 价值分 | 价格 | 城市 | 标题 | 链接 |",
                "| :--- | :---: | :---: | :--- | :--- | :--- |",
            ]
        )
        for ov in overflow_list[:15]:
            ov_title = str(ov.get("title") or "").replace("|", "/").replace("\n", " ")[:36]
            ov_link = clean_desktop_link(str(ov.get("item_url") or ""))
            ov_price = ov.get("price_raw") or ov.get("price") or "-"
            lines.append(
                f"| `{ov.get('task_id', '-')}` | {ov.get('priority_score', '-')} | ¥{ov_price} | {ov.get('city') or '-'} | {ov_title} | {ov_link} |"
            )
        lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


def _evaluate_page_novelty(
    page_items: list[dict[str, Any]],
    *,
    task: WatchTask,
    db: Database,
    recheck_price_drops: bool,
    seen_in_run: set[str],
) -> tuple[int, int, float]:
    """Count unseen or price-drop-eligible items on a search page without mutating seen_in_run."""
    total = len(page_items)
    if total == 0:
        return 0, 0, 0.0
    novel = 0
    for item in page_items:
        iid = str(item.get("item_id") or "").strip()
        if not iid or iid in seen_in_run:
            continue
        if not db.is_seen(task.id, iid):
            novel += 1
        elif recheck_price_drops and db.should_recheck_price_drop(
            task.id,
            iid,
            item.get("price"),
            min_price=task.min_price,
            max_price=task.max_price,
        ):
            novel += 1
    return novel, total, (novel / total)


def _empty_task_meta(task_id: str, **overrides: Any) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "task_id": task_id,
        "pages_fetched": 0,
        "adaptive_pages_used": 0,
        "price_drop_rechecked": 0,
        "stage1_passed": 0,
        "detail_requests": 0,
        "detail_filtered": 0,
        "candidates": 0,
        "burst_used": 0,
        "overflow_count": 0,
        "overflow_items": [],
        "ocr_scanned_items": 0,
        "ocr_matched_reports": 0,
        "ocr_hard_rejected": 0,
        "ocr_provider": "",
    }
    meta.update(overrides)
    return meta


def _scan_single_task_with_cdp(
    *,
    cdp: CDPClient,
    task: WatchTask,
    app_config: AppConfig,
    db: Database,
    run_id: str,
    run_dir: Path,
    dry_run: bool,
    log_callback: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], int, int, str, str, dict[str, Any]]:
    """Execute search UI filters, pagination, Stage-1 hard filter, Stage-2 details, and seller profiles."""
    # Step 0: Warm-up visit on homepage like a real user
    cdp.navigate("https://www.goofish.com/", wait_sec=2.0)
    cdp.evaluate("window.scrollBy(0, Math.floor(Math.random() * 400 + 150))")
    cdp.drain_events(1.0)

    # Step 1: Navigate to search page
    search_url = f"https://www.goofish.com/search?q={quote(task.keyword)}"
    cdp.start_capture(("idlemtopsearch",))
    cdp.navigate(search_url, wait_sec=3.5)
    search_payloads = cdp.collect_captured_json()

    block_reason = next((detect_mtop_block(p) for p in search_payloads if detect_mtop_block(p)), None)
    gate = check_page_gate(cdp) or block_reason
    if gate:
        msg = (
            "检测到闲鱼登录墙或游客会话受限（需要导入小号 Cookie JSON 或扫码登录）。"
            if gate == "login_required"
            else "检测到闲鱼安全验证/滑块，请手动打开浏览器完成验证。"
        )
        return [], 0, 0, gate, msg, {"task_id": task.id, "stage1_passed": 0, "detail_requests": 0, "detail_filtered": 0, "candidates": 0, "burst_used": 0, "overflow_count": 0, "overflow_items": []}

    _dismiss_ad_modal(cdp)

    # Step 2: Apply Goofish native UI filters
    new_pub = task.new_publish_option or ("最新" if app_config.scraping.sort_by == "latest" else "")
    if new_pub and new_pub != "__none__":
        if _click_exact_visible_text(cdp, "新发布"):
            cdp.drain_events(1.2)
            cdp.start_capture(("idlemtopsearch",))
            if _click_exact_visible_text(cdp, new_pub):
                cdp.drain_events(2.5)
                refreshed = cdp.collect_captured_json()
                if refreshed:
                    search_payloads = refreshed

    if task.personal_only:
        cdp.start_capture(("idlemtopsearch",))
        if _click_exact_visible_text(cdp, "个人闲置"):
            cdp.drain_events(2.5)
            refreshed = cdp.collect_captured_json()
            if refreshed:
                search_payloads = refreshed

    if task.free_shipping:
        cdp.start_capture(("idlemtopsearch",))
        if _click_exact_visible_text(cdp, "包邮"):
            cdp.drain_events(2.5)
            refreshed = cdp.collect_captured_json()
            if refreshed:
                search_payloads = refreshed

    if task.region:
        cdp.start_capture(("idlemtopsearch",))
        if _apply_region_filter(cdp, task.region):
            cdp.drain_events(2.5)
            refreshed = cdp.collect_captured_json()
            if refreshed:
                search_payloads = refreshed

    if task.min_price is not None or task.max_price is not None:
        cdp.start_capture(("idlemtopsearch",))
        if _apply_price_inputs(cdp, task.min_price, task.max_price):
            cdp.drain_events(2.5)
            refreshed = cdp.collect_captured_json()
            if refreshed:
                search_payloads = refreshed

    gate = check_page_gate(cdp) or next((detect_mtop_block(p) for p in search_payloads if detect_mtop_block(p)), None)
    if gate:
        return [], 0, 0, gate, "应用搜索筛选时触发闲鱼登录或安全验证，已立即停止。", _empty_task_meta(task.id)

    # Step 3: Collect items across configured pages (+ adaptive extra pages when page novelty is high)
    base_pages = max(1, int(task.max_pages or app_config.scraping.max_pages_per_task))
    extra_pages = max(0, int(app_config.scraping.adaptive_extra_pages))
    max_total_pages = base_pages + extra_pages
    novel_ratio_threshold = float(app_config.scraping.adaptive_page_new_ratio)
    recheck_price_drops = bool(app_config.scraping.recheck_price_drops)

    all_extracted: list[dict[str, Any]] = []
    seen_during_paging: set[str] = set()
    pages_fetched = 0
    last_novel_count = 0
    last_novel_ratio = 0.0

    for page_idx in range(1, max_total_pages + 1):
        if page_idx > base_pages:
            if last_novel_count == 0 or last_novel_ratio < novel_ratio_threshold:
                break
            if log_callback is not None:
                try:
                    log_callback(
                        f"[task:{task.id}] 第 {page_idx - 1} 页新商品占比 {last_novel_ratio:.0%} "
                        f"≥ {novel_ratio_threshold:.0%}，触发弹性扩页抓取第 {page_idx} 页..."
                    )
                except Exception:
                    pass

        if page_idx > 1:
            cdp.start_capture(("idlemtopsearch",))
            if not _advance_next_page(cdp):
                break
            cdp.drain_events(3.0)
            search_payloads = cdp.collect_captured_json()
            gate = check_page_gate(cdp) or next(
                (detect_mtop_block(p) for p in search_payloads if detect_mtop_block(p)),
                None,
            )
            if gate:
                return [], len(all_extracted), 0, gate, "翻页时触发登录或安全验证，已立即停止。", _empty_task_meta(task.id, pages_fetched=pages_fetched)

        page_items: list[dict[str, Any]] = []
        for payload in search_payloads:
            page_items.extend(extract_search_items(payload))
        if not page_items and page_idx == 1:
            page_items = _dom_search_fallback(cdp)
        if not page_items:
            break

        pages_fetched = page_idx
        last_novel_count, _, last_novel_ratio = _evaluate_page_novelty(
            page_items,
            task=task,
            db=db,
            recheck_price_drops=recheck_price_drops,
            seen_in_run=seen_during_paging,
        )
        for it in page_items:
            iid = str(it.get("item_id") or "").strip()
            if iid:
                seen_during_paging.add(iid)
        all_extracted.extend(page_items)

    # Deduplicate inside same run
    deduped: list[dict[str, Any]] = []
    local_seen: set[str] = set()
    for item in all_extracted:
        iid = item["item_id"]
        if iid in local_seen:
            continue
        local_seen.add(iid)
        deduped.append(item)

    if not dry_run:
        db.record_price_snapshots(keyword=task.keyword, items=deduped, run_id=run_id)

    current_prices = [float(it["price"]) for it in deduped if it.get("price")]
    historical_prices = db.load_recent_prices(task.keyword, days=app_config.scraping.price_history_days)

    filtered_out_count = 0
    price_drop_rechecked = 0
    passing: list[dict[str, Any]] = []
    for item in deduped:
        if db.is_seen(task.id, item["item_id"]):
            if recheck_price_drops and db.should_recheck_price_drop(
                task.id,
                item["item_id"],
                item.get("price"),
                min_price=task.min_price,
                max_price=task.max_price,
            ):
                price_drop_rechecked += 1
            else:
                continue
        blacklisted, bl_reason = db.is_blacklisted(
            item_id=item["item_id"],
            seller_id=item.get("seller_id"),
            seller_nick=item.get("seller_nick"),
        )
        if blacklisted:
            filtered_out_count += 1
            if not dry_run:
                db.upsert_item(task_id=task.id, item=item, status="filtered_out", filter_reason=f"blacklist:{bl_reason}")
            continue

        flt = apply_hard_filters(item, task)
        if not flt.passed:
            filtered_out_count += 1
            if not dry_run:
                db.upsert_item(task_id=task.id, item=item, status="filtered_out", filter_reason=flt.reason)
            continue
        passing.append(item)

    ranked_passing = rank_stage1_candidates(
        passing,
        current_prices=current_prices,
        historical_prices=historical_prices,
    )
    regular_target = app_config.scraping.max_detail_per_task
    burst_extra = app_config.scraping.high_value_burst_extra
    hard_req_limit = max(regular_target, app_config.scraping.max_detail_requests_per_task)

    candidates: list[dict[str, Any]] = []
    overflow_entries: list[dict[str, Any]] = []
    detail_requests = 0
    detail_filtered_count = 0
    burst_used = 0
    ocr_scanned_items = 0
    ocr_matched_reports = 0
    ocr_hard_rejected = 0
    ocr_provider = ""

    for rank_idx, entry in enumerate(ranked_passing):
        item = entry["item"]
        is_hv = bool(entry["is_high_value"])
        slot = _stage2_slot_decision(
            candidates_count=len(candidates),
            burst_used=burst_used,
            detail_requests=detail_requests,
            is_high_value=is_hv,
            regular_target=regular_target,
            burst_extra=burst_extra,
            hard_req_limit=hard_req_limit,
        )
        if slot == "hard_cap":
            overflow_entries.extend(ranked_passing[rank_idx:])
            break
        if slot == "overflow":
            overflow_entries.append(entry)
            continue

        detail_requests += 1
        _human_delay(app_config.scraping.delay_min_sec, app_config.scraping.delay_max_sec, cdp)

        cdp.start_capture(("idle.pc.detail", "idle.item.detail"))
        cdp.navigate(item["item_url"], wait_sec=3.0)
        detail_payloads = cdp.collect_captured_json()

        detail_block = next((detect_mtop_block(p) for p in detail_payloads if detect_mtop_block(p)), None)
        gate = check_page_gate(cdp) or detail_block
        if gate:
            meta_stats = _empty_task_meta(
                task.id,
                pages_fetched=pages_fetched,
                adaptive_pages_used=max(0, pages_fetched - base_pages),
                price_drop_rechecked=price_drop_rechecked,
                stage1_passed=len(ranked_passing),
                detail_requests=detail_requests,
                detail_filtered=detail_filtered_count,
                candidates=len(candidates),
                burst_used=burst_used,
                overflow_count=len(overflow_entries),
                ocr_scanned_items=ocr_scanned_items,
                ocr_matched_reports=ocr_matched_reports,
                ocr_hard_rejected=ocr_hard_rejected,
                ocr_provider=ocr_provider,
            )
            return candidates, len(deduped), filtered_out_count, gate, "访问商品详情时触发登录或安全验证，已立即停止。", meta_stats

        merged = extract_detail_info(detail_payloads[-1], item) if detail_payloads else _dom_detail_fallback(cdp, item)

        if merged.get("is_available", True) and merged.get("item_status") is None:
            dom_head = str(cdp.evaluate("(document.body.innerText || '').slice(0, 1500)") or "")
            dom_avail, dom_reason = evaluate_item_availability(dom_text=dom_head)
            if not dom_avail:
                merged["is_available"] = False
                merged["unavailable_reason"] = dom_reason

        if merged.get("is_available") is False:
            filtered_out_count += 1
            detail_filtered_count += 1
            reason_val = str(merged.get("unavailable_reason") or "sold_or_offshelf")
            if not dry_run:
                db.upsert_item(
                    task_id=task.id,
                    item=merged,
                    status="filtered_out",
                    filter_reason=f"item_unavailable:{reason_val}",
                    detail=merged,
                )
            continue

        detail_flt = apply_detail_filters(merged, task)
        if not detail_flt.passed:
            filtered_out_count += 1
            detail_filtered_count += 1
            if not dry_run:
                db.upsert_item(
                    task_id=task.id,
                    item=merged,
                    status="filtered_out",
                    filter_reason=detail_flt.reason,
                    detail=merged,
                )
            continue

        # Re-check seller blacklist after detail enriches seller_id/nick
        blacklisted, bl_reason = db.is_blacklisted(
            item_id=merged["item_id"],
            seller_id=merged.get("seller_id"),
            seller_nick=merged.get("seller_nick"),
        )
        if blacklisted:
            filtered_out_count += 1
            detail_filtered_count += 1
            if not dry_run:
                db.upsert_item(task_id=task.id, item=merged, status="filtered_out", filter_reason=f"blacklist:{bl_reason}")
            continue

        local_images = _download_images(
            merged.get("images") or [],
            run_dir / item["item_id"],
            app_config.scraping.max_images_per_item,
            no_proxy=app_config.browser.no_proxy,
            log_callback=log_callback,
        )

        ocr_summary: dict[str, Any] = {}
        if app_config.ocr.enabled and task.ocr_profile and local_images:
            ocr_summary = analyze_item_images_ocr(
                local_images,
                ocr_profile=task.ocr_profile,
                task_exclude_words=task.exclude_words,
                auto_filter_hard_defects=app_config.ocr.auto_filter_hard_defects,
                strict_camera_defect=app_config.ocr.strict_camera_defect,
                max_images=app_config.ocr.max_images_to_scan,
                device=app_config.ocr.device,
                preprocess_images=app_config.ocr.preprocess_images,
                log_callback=log_callback,
            )
            if ocr_summary.get("scanned_count", 0) > 0:
                ocr_scanned_items += 1
            if ocr_summary.get("matched_reports"):
                ocr_matched_reports += 1
            if ocr_summary.get("provider"):
                ocr_provider = str(ocr_summary["provider"])
            if ocr_summary.get("hard_reject") and app_config.ocr.auto_filter_hard_defects:
                ocr_hard_rejected += 1
                filtered_out_count += 1
                detail_filtered_count += 1
                ocr_reason = "；".join(ocr_summary.get("hard_reject_reasons") or ["ocr_hard_defect"])
                if not dry_run:
                    db.upsert_item(
                        task_id=task.id,
                        item=merged,
                        status="filtered_out",
                        filter_reason=f"ocr_defect:{ocr_reason}",
                        detail=merged,
                        local_images=local_images,
                        ocr_summary=ocr_summary,
                    )
                continue

        market_ref = build_market_reference(
            keyword=task.keyword,
            item_price=merged.get("price"),
            current_prices=current_prices,
            historical_prices=historical_prices,
        )

        seller_profile: dict[str, Any] = {}
        seller_id = str(merged.get("seller_id") or "").strip()
        if app_config.scraping.fetch_seller_profile and seller_id:
            cached = db.get_cached_seller_profile(seller_id, app_config.scraping.seller_profile_ttl_sec)
            if cached is not None:
                seller_profile = cached
            else:
                _human_delay(1.2, 2.5, cdp)
                seller_profile = _scrape_seller_profile(cdp, seller_id)
                if not dry_run and seller_profile:
                    db.save_seller_profile(seller_id, seller_profile)

        # Cross-check seller profile's item status for this exact item_id
        sold_in_profile = any(
            str(sp_item.get("item_id") or "") == str(merged["item_id"])
            and str(sp_item.get("status") or "") == "已售"
            for sp_item in (seller_profile.get("items") or [])
            if isinstance(sp_item, dict)
        )
        if sold_in_profile:
            filtered_out_count += 1
            detail_filtered_count += 1
            merged["is_available"] = False
            merged["unavailable_reason"] = "seller_profile:已售"
            if not dry_run:
                db.upsert_item(
                    task_id=task.id,
                    item=merged,
                    status="filtered_out",
                    filter_reason="item_unavailable:seller_profile:已售",
                    detail=merged,
                    seller_profile=seller_profile,
                    local_images=local_images,
                    ocr_summary=ocr_summary,
                )
            continue

        keyword_verdict: dict[str, Any] | None = None
        initial_status = "pending_review"
        if task.decision_mode == "keyword":
            text_blob = " ".join(
                [
                    merged.get("title") or "",
                    merged.get("description") or "",
                    merged.get("seller_nick") or "",
                    " ".join(merged.get("seller_tags") or []),
                ]
            )
            keyword_verdict = evaluate_keyword_rules(task.keyword_rules, text_blob)
            initial_status = "approved" if keyword_verdict["is_recommended"] else "rejected"

        is_burst_candidate = slot == "burst"
        candidate_record = {
            "task_id": task.id,
            "task_name": task.name,
            "decision_mode": task.decision_mode,
            "ai_criteria": task.ai_criteria,
            **merged,
            "market_reference": market_ref,
            "seller_profile": seller_profile,
            "keyword_verdict": keyword_verdict,
            "local_images": local_images,
            "ocr_summary": ocr_summary,
            "priority_score": entry["priority_score"],
            "priority_reasons": entry["priority_reasons"],
            "is_high_value": is_hv,
            "is_burst_candidate": is_burst_candidate,
        }
        candidates.append(candidate_record)
        if is_burst_candidate:
            burst_used += 1

        if not dry_run:
            db.upsert_item(
                task_id=task.id,
                item=merged,
                status=initial_status,
                filter_reason="ok",
                detail=merged,
                market=market_ref,
                seller_profile=seller_profile,
                local_images=local_images,
                ocr_summary=ocr_summary,
            )
            if keyword_verdict is not None:
                db.mark_decision(
                    merged["item_id"],
                    initial_status,
                    keyword_verdict["reason"],
                    task_id=task.id,
                )

    overflow_summary = [
        {
            "task_id": task.id,
            "item_id": ov["item"].get("item_id", ""),
            "title": ov["item"].get("title", ""),
            "price": ov["item"].get("price"),
            "price_raw": ov["item"].get("price_raw", ""),
            "city": ov["item"].get("city", ""),
            "item_url": ov["item"].get("item_url", ""),
            "priority_score": ov["priority_score"],
            "is_high_value": ov["is_high_value"],
        }
        for ov in overflow_entries
    ]
    meta_stats = _empty_task_meta(
        task.id,
        pages_fetched=pages_fetched,
        adaptive_pages_used=max(0, pages_fetched - base_pages),
        price_drop_rechecked=price_drop_rechecked,
        stage1_passed=len(ranked_passing),
        detail_requests=detail_requests,
        detail_filtered=detail_filtered_count,
        candidates=len(candidates),
        burst_used=burst_used,
        overflow_count=len(overflow_summary),
        overflow_items=overflow_summary,
        ocr_scanned_items=ocr_scanned_items,
        ocr_matched_reports=ocr_matched_reports,
        ocr_hard_rejected=ocr_hard_rejected,
        ocr_provider=ocr_provider,
    )
    return candidates, len(deduped), filtered_out_count, "ok", "", meta_stats


def run_scan(
    app_config: AppConfig,
    tasks: list[WatchTask],
    db: Database,
    *,
    dry_run: bool = False,
    force_guest: bool = False,
    log_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Execute one full multi-task scan with FailureGuard and session rotation."""
    def _emit(msg: str) -> None:
        if log_callback is not None:
            try:
                log_callback(msg)
            except Exception:
                pass

    started_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    enabled_tasks = [t for t in tasks if t.enabled]
    _emit(f"[scan:{run_id}] 启动扫描，启用任务数：{len(enabled_tasks)}")

    summary: dict[str, Any] = {
        "run_id": run_id,
        "status": "ok",
        "gate_message": "",
        "tasks_total": len(enabled_tasks),
        "tasks_scanned": 0,
        "tasks_paused": 0,
        "pages_fetched": 0,
        "adaptive_pages_used": 0,
        "price_drop_rechecked": 0,
        "items_seen_total": 0,
        "items_filtered_out": 0,
        "new_candidates": 0,
        "burst_candidates": 0,
        "overflow_count": 0,
        "ocr_scanned_items": 0,
        "ocr_matched_reports": 0,
        "ocr_hard_rejected": 0,
        "ocr_provider": "",
        "sold_prune": {},
        "candidates_json": "",
        "candidates_md": "",
        "candidates": [],
    }

    if not enabled_tasks:
        summary["status"] = "no_enabled_tasks"
        return summary

    guard = FailureGuard(
        db,
        threshold=app_config.guard.failure_threshold,
        pause_seconds=app_config.guard.pause_seconds,
    )
    all_candidates: list[dict[str, Any]] = []
    all_overflow: list[dict[str, Any]] = []
    all_task_stats: list[dict[str, Any]] = []
    run_dir = app_config.storage.candidates_dir / run_id

    for task in enabled_tasks:
        plan = resolve_session_plan(task, app_config, force_guest=force_guest)
        fp_paths = list(plan.state_files) if plan.state_files else ([app_config.browser.profile_dir] if plan.mode == "profile" else [])
        fingerprint = compute_state_fingerprint(fp_paths)

        skip_decision = guard.should_skip(task.id, state_fingerprint=fingerprint)
        if skip_decision.skip:
            summary["tasks_paused"] += 1
            summary["gate_message"] = (
                f"任务 {task.id} 因连续失败已触发熔断暂停至 {skip_decision.paused_until}（原因：{skip_decision.reason}）"
            )
            _emit(f"[task:{task.id}] {summary['gate_message']}")
            continue

        _emit(f"[task:{task.id}] 开始扫描关键词 '{task.keyword}'（策略：{plan.mode}）...")

        attempts: list[tuple[str, list[dict[str, Any]] | None, bool]] = []
        if plan.mode == "account_state":
            for sf in plan.state_files:
                attempts.append((sf.name, load_cookies_from_state_file(sf), True))
        elif plan.mode == "profile":
            attempts.append(("chrome-profile", None, False))
        else:
            attempts.append(("guest", None, True))

        task_status = "ok"
        task_msg = ""
        for account_label, cookies, ephemeral in attempts:
            with open_chrome_cdp(
                app_config.browser,
                for_login=False,
                cookies=cookies,
                ephemeral_profile=ephemeral,
            ) as cdp:
                cands, seen_cnt, flt_cnt, task_status, task_msg, task_meta = _scan_single_task_with_cdp(
                    cdp=cdp,
                    task=task,
                    app_config=app_config,
                    db=db,
                    run_id=run_id,
                    run_dir=run_dir,
                    dry_run=dry_run,
                    log_callback=_emit,
                )

            summary["items_seen_total"] += seen_cnt
            summary["items_filtered_out"] += flt_cnt
            summary["pages_fetched"] += int(task_meta.get("pages_fetched") or 0)
            summary["adaptive_pages_used"] += int(task_meta.get("adaptive_pages_used") or 0)
            summary["price_drop_rechecked"] += int(task_meta.get("price_drop_rechecked") or 0)
            summary["ocr_scanned_items"] += int(task_meta.get("ocr_scanned_items") or 0)
            summary["ocr_matched_reports"] += int(task_meta.get("ocr_matched_reports") or 0)
            summary["ocr_hard_rejected"] += int(task_meta.get("ocr_hard_rejected") or 0)
            if task_meta.get("ocr_provider"):
                summary["ocr_provider"] = str(task_meta["ocr_provider"])
            all_candidates.extend(cands)
            all_overflow.extend(task_meta.get("overflow_items") or [])
            all_task_stats.append({k: v for k, v in task_meta.items() if k != "overflow_items"})
            burst_note = f"（含高价值追加 {task_meta.get('burst_used', 0)}）" if task_meta.get("burst_used") else ""
            overflow_note = f"，留待下轮={task_meta.get('overflow_count', 0)}" if task_meta.get("overflow_count") else ""
            ocr_note = (
                f"，OCR扫描={task_meta.get('ocr_scanned_items', 0)}"
                f"/命中={task_meta.get('ocr_matched_reports', 0)}"
                f"/硬伤拦截={task_meta.get('ocr_hard_rejected', 0)}"
                f"({task_meta.get('ocr_provider') or 'auto'})"
                if task_meta.get("ocr_scanned_items")
                else ""
            )
            _emit(
                f"[task:{task.id}] 账号 {account_label} 完成：状态={task_status}，抓取={seen_cnt}，过滤={flt_cnt}，"
                f"初筛通过={task_meta.get('stage1_passed', 0)}，详查请求={task_meta.get('detail_requests', 0)}，"
                f"新增候选={len(cands)}{burst_note}{overflow_note}{ocr_note}"
            )

            if task_status == "ok":
                summary["tasks_scanned"] += 1
                if not dry_run:
                    guard.record_success(task.id)
                break
            if task_status == "login_required" and len(attempts) > 1:
                _emit(f"[task:{task.id}] 账号 {account_label} 登录态失效，切换下一个小号...")
                # Try next account in rotation pool
                continue
            break

        if task_status != "ok":
            summary["status"] = task_status
            summary["gate_message"] = task_msg
            if not dry_run:
                guard.record_failure(
                    task.id,
                    f"{task_status}:{task_msg}",
                    state_fingerprint=fingerprint,
                )
            if task_status == "verification_required":
                break

    if summary["status"] == "ok" and summary["tasks_paused"] == len(enabled_tasks):
        summary["status"] = "paused_by_guard"

    summary["new_candidates"] = len(all_candidates)
    summary["burst_candidates"] = sum(1 for c in all_candidates if c.get("is_burst_candidate"))
    summary["overflow_count"] = len(all_overflow)
    summary["candidates"] = all_candidates

    if all_candidates:
        json_path, md_path = _write_candidate_reports(
            run_dir,
            run_id,
            all_candidates,
            overflow_items=all_overflow,
            task_stats=all_task_stats,
        )
        summary["candidates_json"] = str(json_path.resolve())
        summary["candidates_md"] = str(md_path.resolve())

    if summary["status"] == "ok" and not dry_run and app_config.maintenance.auto_prune_sold_on_scan:
        try:
            from saltfish.sold_pruner import prune_sold_deals

            summary["sold_prune"] = prune_sold_deals(
                app_config,
                db,
                force=False,
                dry_run=False,
                log_callback=_emit,
            )
        except Exception as exc:
            _emit(f"[prune-sold] 自动清理已售商品异常（已忽略，不影响主扫描）：{exc}")
            summary["sold_prune"] = {"ok": False, "ran": False, "error": str(exc)}

    finished_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    if not dry_run:
        db.record_run(
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            status=summary["status"],
            summary={k: v for k, v in summary.items() if k != "candidates"},
        )

    _emit(
        f"[scan:{run_id}] 扫描结束：status={summary['status']}，新增候选={summary['new_candidates']}，"
        f"OCR扫描={summary['ocr_scanned_items']}（硬伤拦截={summary['ocr_hard_rejected']}，引擎={summary['ocr_provider'] or '-'}）"
    )
    return summary


def check_items_availability(
    app_config: AppConfig,
    item_urls: dict[str, str],
    *,
    delay_min_sec: float = 0.0,
    delay_max_sec: float = 0.0,
    log_callback: Callable[[str], None] | None = None,
) -> dict[str, dict[str, Any]]:
    """Live-check whether items are still on sale via Goofish detail MTOP + DOM fallback.

    Fails open (`checked=False, available=True`) when gated or Chrome fails so valid pushes are never lost.
    """
    cleaned = {str(k).strip(): str(v).strip() for k, v in (item_urls or {}).items() if str(k).strip()}
    if not cleaned:
        return {}

    def _emit(msg: str) -> None:
        if log_callback is not None:
            try:
                log_callback(msg)
            except Exception:
                pass

    results: dict[str, dict[str, Any]] = {}
    try:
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
            gated_reason: str | None = None
            for idx, (iid, raw_url) in enumerate(cleaned.items()):
                if gated_reason is not None:
                    results[iid] = {
                        "checked": False,
                        "available": True,
                        "item_status": None,
                        "item_status_str": "",
                        "reason": f"gate:{gated_reason}",
                    }
                    continue

                if idx > 0 and delay_max_sec > 0:
                    _human_delay(max(0.0, delay_min_sec), max(delay_min_sec, delay_max_sec), cdp)

                target_url = f"https://www.goofish.com/item?id={iid}" if iid.isdigit() else raw_url
                cdp.start_capture(("idle.pc.detail", "idle.item.detail"))
                cdp.navigate(target_url, wait_sec=3.0)
                detail_payloads = cdp.collect_captured_json()

                detail_block = next(
                    (detect_mtop_block(p) for p in detail_payloads if detect_mtop_block(p)),
                    None,
                )
                gate = check_page_gate(cdp) or detail_block
                if gate:
                    gated_reason = gate
                    _emit(f"[prune-sold] 巡检触发安全/登录门槛 ({gate})，提前停止后续检查。")
                    results[iid] = {
                        "checked": False,
                        "available": True,
                        "item_status": None,
                        "item_status_str": "",
                        "reason": f"gate:{gate}",
                    }
                    continue

                if detail_payloads:
                    merged = extract_detail_info(detail_payloads[-1], {"item_id": iid, "item_url": target_url})
                    if merged.get("is_available", True) and merged.get("item_status") is None:
                        dom_head = str(cdp.evaluate("(document.body.innerText || '').slice(0, 1500)") or "")
                        dom_avail, dom_reason = evaluate_item_availability(dom_text=dom_head)
                        if not dom_avail:
                            merged["is_available"] = False
                            merged["unavailable_reason"] = dom_reason
                    results[iid] = {
                        "checked": True,
                        "available": bool(merged.get("is_available", True)),
                        "item_status": merged.get("item_status"),
                        "item_status_str": str(merged.get("item_status_str") or ""),
                        "reason": str(merged.get("unavailable_reason") or "available"),
                    }
                else:
                    dom_head = str(cdp.evaluate("(document.body.innerText || '').slice(0, 1500)") or "")
                    dom_avail, dom_reason = evaluate_item_availability(dom_text=dom_head)
                    results[iid] = {
                        "checked": True,
                        "available": dom_avail,
                        "item_status": None,
                        "item_status_str": "",
                        "reason": dom_reason,
                    }

                if not results[iid]["available"]:
                    _emit(f"[prune-sold] 商品 {iid} 已失效：{results[iid]['reason']}")
    except Exception as exc:
        for iid in cleaned:
            results.setdefault(
                iid,
                {
                    "checked": False,
                    "available": True,
                    "item_status": None,
                    "item_status_str": "",
                    "reason": f"error:{exc}",
                },
            )
    return results
