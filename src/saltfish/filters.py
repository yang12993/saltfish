"""Deterministic Stage-1 hard filtering and keyword-rule engine."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from saltfish.config import WatchTask

_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")
_ASCII_TOKEN_PATTERN = re.compile(r"^[a-z0-9 ]+$")
_ASCII_BOUNDARY = r"[a-z0-9]"

_PICKUP_ONLY_PHRASES = (
    "仅限自提",
    "仅自提",
    "只自提",
    "限自提",
    "只出自提",
    "仅出自提",
    "仅支持自提",
    "只支持自提",
    "仅限面交",
    "仅面交",
    "只面交",
    "只限面交",
    "只出面交",
    "仅出面交",
    "仅支持面交",
    "只支持面交",
    "仅限当面交易",
    "不支持邮寄",
    "不可邮寄",
    "无法邮寄",
    "不能邮寄",
    "拒绝邮寄",
    "不邮寄",
    "不发快递",
    "不寄快递",
    "不发物流",
    "不走快递",
    "外地不发",
    "外地不邮",
    "不出外地",
    "不寄外地",
    "不发外地",
    "仅出本地",
    "只出本地",
    "仅限同城",
    "只限同城",
    "只出同城",
    "仅出同城",
)
_PICKUP_ONLY_RE = re.compile("|".join(re.escape(p) for p in _PICKUP_ONLY_PHRASES))
_PICKUP_NEGATION_PREFIXES = ("不是", "并非", "不仅", "不止", "不只是", "不仅限", "不只限", "不", "非")
_PICKUP_ONLY_TAG_MARKERS = ("仅限自提", "仅自提", "只支持自提", "仅支持自提", "不支持邮寄", "仅限面交", "仅面交")


@dataclass(frozen=True)
class FilterResult:
    """Outcome of applying hard filters to one item."""

    passed: bool
    reason: str = "ok"


def normalize_text(value: str) -> str:
    return " ".join((value or "").lower().split())


def keyword_matches(keyword: str, normalized_text: str) -> bool:
    """Match pure ASCII alphanumeric keywords on word boundaries to avoid false substring hits."""
    kw = normalize_text(keyword)
    if not kw or not normalized_text:
        return False
    if _ASCII_TOKEN_PATTERN.fullmatch(kw):
        pattern = rf"(?<!{_ASCII_BOUNDARY}){re.escape(kw)}(?!{_ASCII_BOUNDARY})"
        return re.search(pattern, normalized_text) is not None
    return kw in normalized_text


def parse_price(raw: Any) -> float | None:
    """Parse Xianyu price fields (supports `万`, `当前价`, lists, numbers)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)

    if isinstance(raw, list):
        text = "".join(str(part) for part in raw)
    else:
        text = str(raw)

    cleaned = (
        text.replace("当前价", "")
        .replace(",", "")
        .replace("￥", "")
        .replace("¥", "")
        .strip()
    )
    if not cleaned:
        return None
    if any(word in cleaned for word in ("面议", "免费", "价格异常", "暂无")):
        return None

    has_wan = "万" in cleaned
    match = _NUMBER_RE.search(cleaned)
    if not match:
        return None
    try:
        val = float(match.group(1))
        return round(val * 10000.0, 2) if has_wan else val
    except ValueError:
        return None


def detect_pickup_only(item: dict[str, Any], *, include_description: bool = False) -> tuple[bool, str]:
    """Detect explicit pickup-only / no-shipping constraints while avoiding false positives."""
    if item.get("pickup_only_flag"):
        reason = str(item.get("pickup_only_reason") or "structured_pickup_only").strip()
        return True, reason

    for tag in item.get("seller_tags") or []:
        tag_text = str(tag or "").strip()
        for marker in _PICKUP_ONLY_TAG_MARKERS:
            if marker in tag_text:
                return True, f"tag:{tag_text}"

    title = str(item.get("title") or "")
    description = str(item.get("description") or item.get("desc") or "") if include_description else ""
    combined = normalize_text(f"{title} {description}" if description else title)
    if not combined:
        return False, ""

    for match in _PICKUP_ONLY_RE.finditer(combined):
        prefix = combined[max(0, match.start() - 5) : match.start()]
        if any(prefix.endswith(neg) for neg in _PICKUP_NEGATION_PREFIXES):
            continue
        return True, match.group(0)
    return False, ""


def apply_hard_filters(item: dict[str, Any], task: WatchTask) -> FilterResult:
    """Evaluate a normalized search item against WatchTask deterministic constraints."""
    if item.get("is_available") is False:
        reason = str(item.get("unavailable_reason") or "sold_or_offshelf").strip()
        return FilterResult(False, f"item_unavailable:{reason}")

    price = item.get("price")
    if price is None:
        price = parse_price(item.get("price_raw"))

    if task.min_price is not None or task.max_price is not None:
        if price is None:
            return FilterResult(False, "price_unparseable")
        if task.min_price is not None and price < task.min_price:
            return FilterResult(False, f"price_below_min:{price}<{task.min_price}")
        if task.max_price is not None and price > task.max_price:
            return FilterResult(False, f"price_above_max:{price}>{task.max_price}")

    title = str(item.get("title") or "")
    seller_nick = str(item.get("seller_nick") or "")
    combined_norm = normalize_text(f"{title} {seller_nick}")
    title_norm = normalize_text(title)

    for word in task.exclude_words:
        if keyword_matches(word, combined_norm):
            return FilterResult(False, f"exclude_word:{word}")

    seller_tags = [str(tag) for tag in (item.get("seller_tags") or [])]
    seller_tags_norm = normalize_text(" ".join(seller_tags))
    for tag in task.exclude_seller_tags:
        if keyword_matches(tag, seller_tags_norm):
            return FilterResult(False, f"exclude_seller_tag:{tag}")

    for word in task.must_include_all:
        if not keyword_matches(word, title_norm):
            return FilterResult(False, f"missing_required:{word}")

    if task.must_include_any:
        if not any(keyword_matches(word, title_norm) for word in task.must_include_any):
            return FilterResult(False, "missing_any_required")

    if task.cities:
        city = str(item.get("city") or "").strip()
        if not city or not any(target in city for target in task.cities):
            return FilterResult(False, f"city_mismatch:{city or 'unknown'}")

    if task.exclude_pickup_only:
        is_pickup, pickup_reason = detect_pickup_only(item, include_description=False)
        if is_pickup:
            return FilterResult(False, f"pickup_only:{pickup_reason}")

    return FilterResult(True, "ok")


def apply_detail_filters(item: dict[str, Any], task: WatchTask) -> FilterResult:
    """Re-run deterministic checks on Stage-2 full detail (description & updated price)."""
    if item.get("is_available") is False:
        reason = str(item.get("unavailable_reason") or "sold_or_offshelf").strip()
        return FilterResult(False, f"item_unavailable:{reason}")

    price = item.get("price")
    if price is None:
        price = parse_price(item.get("price_raw"))
    if price is not None:
        if task.min_price is not None and price < task.min_price:
            return FilterResult(False, f"detail_price_below_min:{price}<{task.min_price}")
        if task.max_price is not None and price > task.max_price:
            return FilterResult(False, f"detail_price_above_max:{price}>{task.max_price}")

    title = str(item.get("title") or "")
    description = str(item.get("description") or item.get("desc") or "")
    seller_nick = str(item.get("seller_nick") or "")
    combined_norm = normalize_text(f"{title} {description} {seller_nick}")

    for word in task.exclude_words:
        if keyword_matches(word, combined_norm):
            return FilterResult(False, f"detail_exclude_word:{word}")

    if task.exclude_pickup_only:
        is_pickup, pickup_reason = detect_pickup_only(item, include_description=True)
        if is_pickup:
            return FilterResult(False, f"detail_pickup_only:{pickup_reason}")

    return FilterResult(True, "ok")


def evaluate_keyword_rules(keywords: list[str], search_text: str) -> dict[str, Any]:
    """Evaluate OR keyword rules for `decision_mode: keyword` tasks."""
    normalized_text = normalize_text(search_text)
    dedup_keywords: list[str] = []
    seen: set[str] = set()
    for raw in keywords or []:
        kw = normalize_text(str(raw).strip())
        if kw and kw not in seen:
            seen.add(kw)
            dedup_keywords.append(kw)

    if not normalized_text:
        return {
            "is_recommended": False,
            "reason": "可匹配文本为空，关键词规则无法执行。",
            "matched_keywords": [],
        }
    if not dedup_keywords:
        return {
            "is_recommended": False,
            "reason": "未配置 keyword_rules 关键词规则。",
            "matched_keywords": [],
        }

    matched = [kw for kw in dedup_keywords if keyword_matches(kw, normalized_text)]
    if matched:
        return {
            "is_recommended": True,
            "reason": f"命中 {len(matched)} 个关键词规则：{', '.join(matched)}",
            "matched_keywords": matched,
        }
    return {
        "is_recommended": False,
        "reason": "未命中任何 keyword_rules 关键词。",
        "matched_keywords": [],
    }
