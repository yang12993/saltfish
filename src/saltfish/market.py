"""Market price history aggregation and deal positioning."""

from __future__ import annotations

import math
import re
from datetime import datetime
from statistics import median
from typing import Any

_POSITIVE_VALUE_SIGNALS = (
    "美版",
    "日版",
    "韩版",
    "欧版",
    "加版",
    "外版",
    "ll/a",
    "无锁",
    "全原",
    "纯原",
    "原装",
    "自用",
    "个人",
    "一手",
    "爱思",
    "128g",
    "256g",
    "换电池",
)
_WEAK_DEALER_SIGNALS = (
    "多台",
    "批发",
    "大量",
    "拍前",
    "询价",
    "详聊报价",
    "报价",
    "店保",
    "工作室",
    "小铺",
    "数码店",
    "数码馆",
    "机行",
)
_MIN_AGO_RE = re.compile(r"(\d+)\s*分钟前")
_HOUR_AGO_RE = re.compile(r"(\d+)\s*小时前")


def _percentile(sorted_values: list[float], ratio: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * ratio
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return sorted_values[low]
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (pos - low)


def _summarize(prices: list[float]) -> dict[str, Any]:
    valid = sorted(float(p) for p in prices if p is not None and p > 0)
    if not valid:
        return {
            "count": 0,
            "min": None,
            "p25": None,
            "median": None,
            "max": None,
        }
    return {
        "count": len(valid),
        "min": round(valid[0], 2),
        "p25": round(_percentile(valid, 0.25), 2),
        "median": round(float(median(valid)), 2),
        "max": round(valid[-1], 2),
    }


def build_market_reference(
    *,
    keyword: str,
    item_price: float | None,
    current_prices: list[float],
    historical_prices: list[float],
) -> dict[str, Any]:
    """Compute current-page and 30-day market stats plus price positioning label."""
    current_stats = _summarize(current_prices)
    history_stats = _summarize(historical_prices)

    baseline_median = history_stats["median"] if history_stats["count"] >= 3 else current_stats["median"]
    baseline_p25 = history_stats["p25"] if history_stats["count"] >= 3 else current_stats["p25"]

    diff_vs_median_pct: float | None = None
    position_label = "样本不足"

    if item_price is not None and item_price > 0 and baseline_median and baseline_median > 0:
        diff_vs_median_pct = round((item_price - baseline_median) / baseline_median * 100.0, 1)
        if baseline_p25 is not None and item_price <= baseline_p25 and diff_vs_median_pct <= -12.0:
            position_label = "明显低价/疑似捡漏"
        elif diff_vs_median_pct <= -5.0:
            position_label = "低于中位数"
        elif diff_vs_median_pct <= 8.0:
            position_label = "市场均价区间"
        else:
            position_label = "高于中位数"

    return {
        "keyword": keyword,
        "item_price": item_price,
        "current": current_stats,
        "history": history_stats,
        "baseline_median": baseline_median,
        "diff_vs_median_pct": diff_vs_median_pct,
        "position_label": position_label,
    }


def _freshness_bonus(publish_time: str, now: datetime) -> tuple[int, str]:
    text = str(publish_time or "").strip()
    if not text:
        return 0, ""
    if "刚刚" in text:
        return 10, "刚发布"
    m_min = _MIN_AGO_RE.search(text)
    if m_min:
        mins = int(m_min.group(1))
        if mins <= 60:
            return 10, "1小时内发布"
        return 5, "近期发布"
    m_hr = _HOUR_AGO_RE.search(text)
    if m_hr:
        hrs = int(m_hr.group(1))
        if hrs <= 1:
            return 10, "1小时内发布"
        if hrs <= 6:
            return 5, "6小时内发布"
        return 0, ""
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            age_min = (now - dt).total_seconds() / 60.0
            if 0 <= age_min <= 60:
                return 10, "1小时内发布"
            if 0 <= age_min <= 360:
                return 5, "6小时内发布"
            return 0, ""
        except ValueError:
            continue
    return 0, ""


def score_stage1_candidate(
    item: dict[str, Any],
    *,
    baseline_median: float | None,
    baseline_p25: float | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Score a Stage-1 passing search card (0 extra network calls) for detail-crawl priority."""
    ref_now = now or datetime.now()
    score = 0
    reasons: list[str] = []
    has_strong_price = False
    has_high_credit = False
    has_dealer_signal = False

    price = item.get("price")
    if isinstance(price, (int, float)) and price > 0 and baseline_median and baseline_median > 0:
        diff_pct = round((float(price) - baseline_median) / baseline_median * 100.0, 1)
        if baseline_p25 and float(price) < baseline_p25 * 0.6:
            score += 8
            reasons.append(f"极低价需防引流({diff_pct:+.1f}%)")
        elif baseline_p25 and float(price) <= baseline_p25:
            score += 35
            has_strong_price = True
            reasons.append(f"≤行情P25({diff_pct:+.1f}%)")
        elif diff_pct <= -10.0:
            score += 30
            has_strong_price = True
            reasons.append(f"低于中位数({diff_pct:+.1f}%)")
        elif diff_pct <= 0.0:
            score += 20
            reasons.append(f"低于中位数({diff_pct:+.1f}%)")
        elif diff_pct <= 8.0:
            score += 8
            reasons.append("均价区间")

    tags_blob = " ".join(str(t) for t in (item.get("seller_tags") or []))
    credit_blob = f"{tags_blob} {item.get('seller_credit') or ''}"
    if "信用极好" in credit_blob:
        score += 22
        has_high_credit = True
        reasons.append("信用极好")
    elif "信用优秀" in credit_blob:
        score += 12
        has_high_credit = True
        reasons.append("信用优秀")
    if "验货宝" in tags_blob:
        score += 4
        reasons.append("验货宝")
    if "包邮" in tags_blob or "freeShippingIcon" in tags_blob:
        score += 3
        reasons.append("包邮")

    title_lower = str(item.get("title") or "").lower()
    pos_hits = [kw for kw in _POSITIVE_VALUE_SIGNALS if kw in title_lower]
    if pos_hits:
        score += min(24, len(pos_hits) * 4)
        reasons.append("正向词:" + "/".join(pos_hits[:3]))

    dealer_blob = f"{title_lower} {str(item.get('seller_nick') or '').lower()}"
    dealer_hits = [kw for kw in _WEAK_DEALER_SIGNALS if kw in dealer_blob]
    if dealer_hits:
        has_dealer_signal = True
        score -= min(36, len(dealer_hits) * 18)
        reasons.append("疑似机商降权:" + "/".join(dealer_hits[:2]))

    fresh_pts, fresh_label = _freshness_bonus(str(item.get("publish_time") or ""), ref_now)
    if fresh_pts > 0:
        score += fresh_pts
        reasons.append(fresh_label)

    is_high_value = (
        (not has_dealer_signal)
        and score >= 55
        and (has_strong_price or (has_high_credit and score >= 60))
    )
    return {
        "score": score,
        "is_high_value": is_high_value,
        "reasons": reasons,
    }


def rank_stage1_candidates(
    items: list[dict[str, Any]],
    *,
    current_prices: list[float],
    historical_prices: list[float],
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Rank Stage-1 passing items by deal priority score while preserving order on ties."""
    current_stats = _summarize(current_prices)
    history_stats = _summarize(historical_prices)
    baseline_median = history_stats["median"] if history_stats["count"] >= 3 else current_stats["median"]
    baseline_p25 = history_stats["p25"] if history_stats["count"] >= 3 else current_stats["p25"]

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, item in enumerate(items):
        meta = score_stage1_candidate(
            item,
            baseline_median=baseline_median,
            baseline_p25=baseline_p25,
            now=now,
        )
        scored.append(
            (
                -int(meta["score"]),
                idx,
                {
                    "item": item,
                    "priority_score": int(meta["score"]),
                    "is_high_value": bool(meta["is_high_value"]),
                    "priority_reasons": list(meta["reasons"]),
                },
            )
        )
    scored.sort(key=lambda tup: (tup[0], tup[1]))
    return [entry for _, _, entry in scored]
