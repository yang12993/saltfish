"""Market price history aggregation and deal positioning."""

from __future__ import annotations

import math
from statistics import median
from typing import Any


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
