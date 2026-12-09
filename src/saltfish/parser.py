"""Defensive parsers for Goofish MTOP search, detail, and seller profile JSON payloads."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from saltfish.filters import parse_price

_VERIFICATION_MARKERS = (
    "RGV587_ERROR",
    "FAIL_SYS_USER_VALIDATE",
    "FAIL_SYS_TRAFFIC_LIMIT",
    "FAIL_SYS_ANTI_SPIDER",
)

_LOGIN_MARKERS = (
    "FAIL_SYS_SESSION_EXPIRED",
    "FAIL_SYS_ILLEGAL_ACCESS",
    "FAIL_SYS_TOKEN_EXOIRED",
    "FAIL_SYS_TOKEN_EXPIRED",
)

_UNAVAILABLE_STATUS_STRINGS = (
    "卖掉了",
    "已卖出",
    "已售",
    "已下架",
    "已删除",
    "宝贝不存在",
    "商品不存在",
    "已拍下",
    "已失效",
    "交易中",
    "已结束",
    "来晚了",
)

_UNAVAILABLE_RET_MARKERS = (
    "ITEM_NOT_FOUND",
    "ITEM_NOT_EXIST",
    "ITEM_OFF_SHELF",
    "ITEM_DELETED",
    "ITEM_SOLD",
    "FAIL_BIZ_ITEM_NOT_EXIST",
)

_UNAVAILABLE_TAG_MARKERS = ("卖掉了", "已卖出", "已售", "已下架")
_UNAVAILABLE_DOM_EXACT_LINES = (
    "卖掉了",
    "已卖出",
    "已下架",
    "宝贝已下架",
    "商品已下架",
    "已删除",
    "宝贝不存在",
    "已拍下",
)
_UNAVAILABLE_DOM_SUBSTRINGS = (
    "宝贝已下架",
    "商品已下架",
    "宝贝不存在",
    "来晚了，宝贝",
)


_PICKUP_ONLY_MARKERS = (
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
    "仅支持面交",
    "只支持面交",
    "不支持邮寄",
    "不支持快递",
    "仅限当面交易",
)


def _detect_structured_pickup_only(
    *nodes: Any,
    tags: list[str] | None = None,
) -> tuple[bool, str]:
    """Detect explicit pickup-only / no-shipping flags in Goofish MTOP payloads."""
    for tag in tags or []:
        t = str(tag or "").strip()
        for marker in _PICKUP_ONLY_MARKERS:
            if marker in t:
                return True, f"tag:{t}"

    for node in nodes:
        if not isinstance(node, dict):
            continue
        for bool_key in ("onlySelfPickup", "selfPickupOnly", "pickupOnly", "onlyFaceToFace"):
            val = node.get(bool_key)
            if val is True or (isinstance(val, str) and val.strip().lower() in ("true", "1", "yes")):
                return True, f"field:{bool_key}"
        for mail_key in ("supportMail", "supportExpress", "canMail", "canExpress", "canPost"):
            if node.get(mail_key) is False:
                return True, f"field:{mail_key}=false"
        for text_key in ("deliveryType", "tradeType", "postInfo", "logisticsInfo", "tradeMode", "pickupDesc"):
            raw = node.get(text_key)
            if raw is None:
                continue
            raw_str = str(raw)
            for marker in _PICKUP_ONLY_MARKERS:
                if marker in raw_str:
                    return True, f"{text_key}:{marker}"
        for list_key in ("serviceTags", "tradeTags", "postTags", "logisticsTags"):
            for tag_text in _extract_tags(node.get(list_key)):
                for marker in _PICKUP_ONLY_MARKERS:
                    if marker in tag_text:
                        return True, f"{list_key}:{tag_text}"
    return False, ""


def evaluate_item_availability(
    *,
    item_status: Any = None,
    item_status_str: str = "",
    ret_codes: list[Any] | None = None,
    dom_text: str = "",
    tags: list[str] | None = None,
) -> tuple[bool, str]:
    """Determine whether a Goofish item is still on sale (`available`) or sold/off-shelf."""
    if ret_codes:
        joined_ret = " ".join(str(entry) for entry in ret_codes)
        for marker in _UNAVAILABLE_RET_MARKERS:
            if marker in joined_ret:
                return False, f"mtop_ret:{marker}"

    status_str = str(item_status_str or "").strip()
    if item_status is not None and not isinstance(item_status, bool):
        raw_str = str(item_status).strip()
        if raw_str:
            try:
                status_int = int(raw_str)
                if status_int != 0:
                    detail = f"({status_str})" if status_str else ""
                    return False, f"item_status={status_int}{detail}"
            except ValueError:
                pass

    if status_str:
        for marker in _UNAVAILABLE_STATUS_STRINGS:
            if marker in status_str:
                return False, f"status_str:{status_str}"

    for tag in tags or []:
        tag_text = str(tag or "").strip()
        for marker in _UNAVAILABLE_TAG_MARKERS:
            if marker in tag_text:
                return False, f"tag:{tag_text}"

    if dom_text:
        head = dom_text
        for cut_marker in ("为你推荐", "猜你喜欢"):
            idx = head.find(cut_marker)
            if idx != -1:
                head = head[:idx]
        for line in head.splitlines():
            trimmed = line.strip()
            if trimmed in _UNAVAILABLE_DOM_EXACT_LINES:
                return False, f"dom:{trimmed}"
        for marker in _UNAVAILABLE_DOM_SUBSTRINGS:
            if marker in head:
                return False, f"dom:{marker}"

    return True, "available"


def normalize_url(url: str) -> str:
    """Normalize protocol-relative image URLs and fleamarket:// deep links."""
    cleaned = str(url or "").strip()
    if cleaned.startswith("//"):
        return f"https:{cleaned}"
    if cleaned.startswith("fleamarket://"):
        return cleaned.replace("fleamarket://", "https://www.goofish.com/", 1)
    return cleaned


def format_registration_days(days_raw: Any) -> str:
    """Convert Goofish userRegDay integer into human-readable Chinese duration."""
    try:
        days = int(days_raw)
    except (TypeError, ValueError):
        return ""
    if days <= 0:
        return ""
    years, rem = divmod(days, 365)
    months = rem // 30
    if years > 0 and months > 0:
        return f"{years}年{months}个月"
    if years > 0:
        return f"{years}年"
    if months > 0:
        return f"{months}个月"
    return f"{days}天"


def detect_mtop_block(payload: dict[str, Any]) -> str | None:
    """Detect MTOP anti-bot verification or expired session codes."""
    if not isinstance(payload, dict):
        return None
    ret_list = payload.get("ret") or []
    joined = " ".join(str(entry) for entry in ret_list)
    for marker in _VERIFICATION_MARKERS:
        if marker in joined:
            return "verification_required"
    for marker in _LOGIN_MARKERS:
        if marker in joined:
            return "login_required"
    return None


def _extract_tags(node: Any) -> list[str]:
    tags: list[str] = []
    if not isinstance(node, list):
        return tags
    for entry in node:
        if isinstance(entry, str) and entry.strip():
            tags.append(entry.strip())
        elif isinstance(entry, dict):
            data_node = entry.get("data") if isinstance(entry.get("data"), dict) else entry
            for key in ("text", "tagName", "title", "content"):
                val = data_node.get(key)
                if isinstance(val, str) and val.strip():
                    tags.append(val.strip())
                    break
    return tags


def _price_from_list(parts: list[Any]) -> str:
    tokens: list[str] = []
    for part in parts:
        if isinstance(part, dict):
            val = part.get("text")
            if val is not None:
                tokens.append(str(val))
        elif part is not None:
            tokens.append(str(part))
    return "".join(tokens).strip()


def _format_publish_time(raw_ts: Any) -> str:
    ts_str = str(raw_ts or "").strip()
    if ts_str.isdigit() and len(ts_str) >= 10:
        try:
            ms = int(ts_str)
            sec = ms / 1000.0 if len(ts_str) >= 13 else float(ms)
            return datetime.fromtimestamp(sec).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return ts_str
    return ts_str


def _normalize_search_card(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize multiple observed Goofish search card JSON layouts."""
    if not isinstance(entry, dict):
        return None

    data_node = entry.get("data") if isinstance(entry.get("data"), dict) else entry
    item_node = data_node.get("item") if isinstance(data_node.get("item"), dict) else {}
    main_node = item_node.get("main") if isinstance(item_node.get("main"), dict) else {}
    ex_content = main_node.get("exContent") if isinstance(main_node.get("exContent"), dict) else {}
    click_args = (
        (main_node.get("clickParam") or {}).get("args")
        if isinstance(main_node.get("clickParam"), dict)
        else {}
    )

    candidate = ex_content or data_node
    item_id = (
        candidate.get("itemId")
        or data_node.get("itemId")
        or (click_args.get("item_id") if isinstance(click_args, dict) else None)
        or (click_args.get("id") if isinstance(click_args, dict) else None)
    )
    if not item_id:
        return None
    item_id_str = str(item_id).strip()
    if not item_id_str:
        return None

    title = str(
        candidate.get("title")
        or data_node.get("title")
        or (candidate.get("detailParams") or {}).get("title")
        or ""
    ).strip()

    price_source = (
        candidate.get("price")
        or data_node.get("price")
        or (data_node.get("itemCard") or {}).get("superSku", {}).get("price")
        or ""
    )
    if isinstance(price_source, list):
        price_raw = _price_from_list(price_source)
    elif isinstance(price_source, dict):
        price_raw = str(price_source.get("price") or price_source.get("text") or "")
    else:
        price_raw = str(price_source)
    price_raw = price_raw.replace("当前价", "").strip()
    price = parse_price(price_raw)

    ori_price = str(candidate.get("oriPrice") or data_node.get("oriPrice") or "").strip()

    city = str(
        candidate.get("area")
        or candidate.get("city")
        or data_node.get("city")
        or data_node.get("area")
        or ""
    ).strip()

    seller_obj = candidate.get("seller") if isinstance(candidate.get("seller"), dict) else {}
    if not seller_obj and isinstance(data_node.get("seller"), dict):
        seller_obj = data_node["seller"]
    seller_nick = str(
        candidate.get("userNickName")
        or candidate.get("userNick")
        or seller_obj.get("nick")
        or seller_obj.get("nickName")
        or ""
    ).strip()
    seller_id = str(
        seller_obj.get("userId")
        or seller_obj.get("sellerId")
        or candidate.get("userId")
        or ""
    ).strip()

    tags: list[str] = []
    if isinstance(click_args, dict) and click_args.get("tag") == "freeship":
        tags.append("包邮")
    r1 = (candidate.get("fishTags") or {}).get("r1") if isinstance(candidate.get("fishTags"), dict) else None
    if isinstance(r1, dict):
        for tag_text in _extract_tags(r1.get("tagList")):
            tags.append(tag_text)
    for tag_field in ("fishTags", "tagList", "sellerTags"):
        tags.extend(_extract_tags(candidate.get(tag_field)))
        if data_node is not candidate:
            tags.extend(_extract_tags(data_node.get(tag_field)))
    dedup_tags = list(dict.fromkeys(tags))

    pics = candidate.get("pics") or data_node.get("pics") or []
    cover_url = ""
    if candidate.get("picUrl"):
        cover_url = normalize_url(str(candidate["picUrl"]))
    elif isinstance(pics, list) and pics:
        first_pic = pics[0]
        if isinstance(first_pic, str):
            cover_url = normalize_url(first_pic)
        elif isinstance(first_pic, dict):
            cover_url = normalize_url(str(first_pic.get("url") or first_pic.get("picUrl") or ""))

    publish_time = _format_publish_time(
        candidate.get("publishTime")
        or (click_args.get("publishTime") if isinstance(click_args, dict) else "")
    )

    want_raw = (
        (click_args.get("wantNum") if isinstance(click_args, dict) else None)
        or candidate.get("wantCount")
        or data_node.get("wantCount")
        or 0
    )
    try:
        want_count = int(want_raw)
    except (TypeError, ValueError):
        want_count = 0

    raw_target_url = str(main_node.get("targetUrl") or "").strip()
    item_url = f"https://www.goofish.com/item?id={item_id_str}"
    if raw_target_url and "item?id=" in raw_target_url:
        normalized_target = normalize_url(raw_target_url)
        if normalized_target.startswith("https://www.goofish.com/"):
            item_url = normalized_target

    raw_status = candidate.get("itemStatus")
    if raw_status is None:
        raw_status = data_node.get("itemStatus")
    if raw_status is None and isinstance(click_args, dict):
        raw_status = click_args.get("itemStatus")
    status_str = str(candidate.get("itemStatusStr") or data_node.get("itemStatusStr") or "").strip()
    is_available, unavail_reason = evaluate_item_availability(
        item_status=raw_status,
        item_status_str=status_str,
        tags=dedup_tags,
    )
    pickup_only_flag, pickup_only_reason = _detect_structured_pickup_only(
        candidate,
        data_node,
        tags=dedup_tags,
    )

    return {
        "item_id": item_id_str,
        "title": title,
        "price": price,
        "price_raw": price_raw,
        "ori_price": ori_price,
        "city": city,
        "seller_id": seller_id,
        "seller_nick": seller_nick,
        "seller_tags": dedup_tags,
        "publish_time": publish_time,
        "want_count": want_count,
        "cover_url": cover_url,
        "item_url": item_url,
        "item_status": raw_status,
        "item_status_str": status_str,
        "is_available": is_available,
        "unavailable_reason": "" if is_available else unavail_reason,
        "pickup_only_flag": pickup_only_flag,
        "pickup_only_reason": pickup_only_reason,
    }


def extract_search_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized search items from a Goofish MTOP search JSON payload."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, dict):
        return []

    result_list = data.get("resultList") or data.get("items") or []
    if not isinstance(result_list, list):
        return []

    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for entry in result_list:
        normalized = _normalize_search_card(entry)
        if not normalized:
            continue
        item_id = normalized["item_id"]
        if item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        items.append(normalized)
    return items


def extract_detail_info(payload: dict[str, Any], fallback_item: dict[str, Any]) -> dict[str, Any]:
    """Extract detailed description, seller metadata, and image URLs from detail MTOP payload."""
    merged = dict(fallback_item)
    ret_codes = payload.get("ret") if isinstance(payload, dict) else None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        is_avail, unavail_reason = evaluate_item_availability(ret_codes=ret_codes)
        merged.setdefault("description", "")
        merged.setdefault("images", [fallback_item["cover_url"]] if fallback_item.get("cover_url") else [])
        merged.setdefault("seller_id", "")
        merged.setdefault("seller_credit", "")
        merged.setdefault("seller_reg_duration", "")
        merged.setdefault("seller_item_count", "")
        merged.setdefault("view_count", 0)
        merged["item_status"] = None
        merged["item_status_str"] = ""
        merged["is_available"] = is_avail
        merged["unavailable_reason"] = "" if is_avail else unavail_reason
        return merged

    item_do = data.get("itemDO") or data.get("item") or {}
    seller_do = data.get("sellerDO") or data.get("seller") or {}
    interaction = data.get("interaction") or {}

    title = str(item_do.get("title") or merged.get("title") or "").strip()
    description = str(
        item_do.get("desc")
        or item_do.get("description")
        or item_do.get("itemDesc")
        or ""
    ).strip()

    price_obj = item_do.get("soldPrice") or item_do.get("price")
    if isinstance(price_obj, dict):
        price_raw = str(price_obj.get("price") or price_obj.get("text") or merged.get("price_raw") or "")
    elif price_obj is not None:
        price_raw = str(price_obj)
    else:
        price_raw = str(merged.get("price_raw") or "")

    price = parse_price(price_raw)
    if price is None:
        price = merged.get("price")

    raw_images: list[str] = []
    for key in ("imageInfos", "images", "pics"):
        img_list = item_do.get(key)
        if isinstance(img_list, list):
            for entry in img_list:
                if isinstance(entry, str):
                    raw_images.append(normalize_url(entry))
                elif isinstance(entry, dict):
                    u = entry.get("url") or entry.get("picUrl") or entry.get("imageUrl")
                    if u:
                        raw_images.append(normalize_url(str(u)))

    if not raw_images and merged.get("cover_url"):
        raw_images.append(normalize_url(str(merged["cover_url"])))
    images = [u for u in dict.fromkeys(raw_images) if u]

    seller_id = str(
        seller_do.get("sellerId")
        or seller_do.get("userId")
        or merged.get("seller_id")
        or ""
    ).strip()

    seller_nick = str(
        seller_do.get("nick")
        or seller_do.get("nickName")
        or merged.get("seller_nick")
        or ""
    ).strip()

    seller_tags = list(merged.get("seller_tags") or [])
    for key in ("userTagList", "zhimaLevelInfo", "sellerTags"):
        val = seller_do.get(key)
        if isinstance(val, list):
            seller_tags.extend(_extract_tags(val))
        elif isinstance(val, dict) and val.get("levelName"):
            seller_tags.append(str(val["levelName"]))
    seller_tags = list(dict.fromkeys(seller_tags))

    zhima_level = (seller_do.get("zhimaLevelInfo") or {}).get("levelName") if isinstance(seller_do.get("zhimaLevelInfo"), dict) else ""
    credit_candidates = (
        zhima_level,
        seller_do.get("zhimaAuth"),
        seller_do.get("creditLevel"),
        seller_do.get("goodRate"),
    )
    seller_credit = ""
    for cand in credit_candidates:
        if cand is None or isinstance(cand, bool):
            continue
        text = str(cand).strip()
        if text:
            seller_credit = text
            break
    seller_reg_duration = format_registration_days(seller_do.get("userRegDay"))
    seller_item_count = str(seller_do.get("itemCount") or seller_do.get("publishCount") or "").strip()

    city = str(
        item_do.get("area")
        or item_do.get("city")
        or seller_do.get("city")
        or merged.get("city")
        or ""
    ).strip()

    want_count = item_do.get("wantCnt") or interaction.get("wantCount") or merged.get("want_count") or 0
    view_count = item_do.get("browseCnt") or interaction.get("readCount") or 0

    raw_status = item_do.get("itemStatus")
    status_str = str(item_do.get("itemStatusStr") or "").strip()
    is_available, unavail_reason = evaluate_item_availability(
        item_status=raw_status,
        item_status_str=status_str,
        ret_codes=ret_codes,
    )
    pickup_only_flag, pickup_only_reason = _detect_structured_pickup_only(
        item_do,
        data,
        tags=seller_tags,
    )
    if merged.get("pickup_only_flag") and not pickup_only_flag:
        pickup_only_flag = True
        pickup_only_reason = str(merged.get("pickup_only_reason") or "")

    merged.update(
        {
            "title": title,
            "description": description,
            "price": price,
            "price_raw": price_raw,
            "images": images,
            "seller_id": seller_id,
            "seller_nick": seller_nick,
            "seller_tags": seller_tags,
            "seller_credit": seller_credit,
            "seller_reg_duration": seller_reg_duration,
            "seller_item_count": seller_item_count,
            "city": city,
            "want_count": int(want_count) if str(want_count).isdigit() else 0,
            "view_count": int(view_count) if str(view_count).isdigit() else 0,
            "item_status": raw_status,
            "item_status_str": status_str,
            "is_available": is_available,
            "unavailable_reason": "" if is_available else unavail_reason,
            "pickup_only_flag": pickup_only_flag,
            "pickup_only_reason": pickup_only_reason,
        }
    )
    return merged


# --- Seller Profile Parsers (aligned with ai-goofish-monitor) ---


def parse_user_head(head_json: dict[str, Any]) -> dict[str, Any]:
    """Parse mtop.idle.web.user.page.head payload."""
    data = head_json.get("data") or {}
    module = data.get("module") or {}
    base = module.get("base") or {}
    tabs = module.get("tabs") or {}

    seller_credit = ""
    buyer_credit = ""
    for tag in base.get("ylzTags") or []:
        if not isinstance(tag, dict):
            continue
        role = (tag.get("attributes") or {}).get("role")
        if role == "seller":
            seller_credit = str(tag.get("text") or "")
        elif role == "buyer":
            buyer_credit = str(tag.get("text") or "")

    return {
        "display_name": str(base.get("displayName") or ""),
        "introduction": str(base.get("introduction") or ""),
        "item_count": (tabs.get("item") or {}).get("number"),
        "rate_count": (tabs.get("rate") or {}).get("number"),
        "seller_credit": seller_credit or "暂无",
        "buyer_credit": buyer_credit or "暂无",
    }


def parse_user_items(items_cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parse mtop.idle.web.xyh.item.list cardList."""
    out: list[dict[str, Any]] = []
    for card in items_cards:
        if not isinstance(card, dict):
            continue
        data = card.get("cardData") or {}
        status_code = data.get("itemStatus")
        status_text = "在售" if status_code == 0 else "已售" if status_code == 1 else f"未知({status_code})"
        out.append(
            {
                "item_id": str(data.get("id") or ""),
                "title": str(data.get("title") or ""),
                "price": (data.get("priceInfo") or {}).get("price"),
                "status": status_text,
            }
        )
    return out


def parse_user_ratings(ratings_cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parse mtop.idle.web.trade.rate.list cardList."""
    out: list[dict[str, Any]] = []
    for card in ratings_cards:
        if not isinstance(card, dict):
            continue
        data = card.get("cardData") or {}
        tag_list = data.get("rateTagList") or []
        role_tag = str(tag_list[0].get("text") if tag_list and isinstance(tag_list[0], dict) else "未知角色")
        rate_val = data.get("rate")
        rate_text = "好评" if rate_val == 1 else "中评" if rate_val == 0 else "差评" if rate_val == -1 else "未知"
        out.append(
            {
                "rate_id": str(data.get("rateId") or ""),
                "feedback": str(data.get("feedback") or ""),
                "rate_text": rate_text,
                "role_tag": role_tag,
                "rater_nick": str(data.get("raterUserNick") or ""),
                "gmt_create": str(data.get("gmtCreate") or ""),
            }
        )
    return out


def calculate_reputation(ratings_cards: list[dict[str, Any]]) -> dict[str, str]:
    """Compute seller and buyer positive rating counts and rates."""
    seller_total = 0
    seller_pos = 0
    buyer_total = 0
    buyer_pos = 0
    for card in ratings_cards:
        if not isinstance(card, dict):
            continue
        data = card.get("cardData") or {}
        tag_list = data.get("rateTagList") or []
        role_tag = str(tag_list[0].get("text") if tag_list and isinstance(tag_list[0], dict) else "")
        rate_val = data.get("rate")
        if "卖家" in role_tag:
            seller_total += 1
            if rate_val == 1:
                seller_pos += 1
        elif "买家" in role_tag:
            buyer_total += 1
            if rate_val == 1:
                buyer_pos += 1

    seller_rate = f"{(seller_pos / seller_total * 100):.1f}%" if seller_total > 0 else "N/A"
    buyer_rate = f"{(buyer_pos / buyer_total * 100):.1f}%" if buyer_total > 0 else "N/A"
    return {
        "seller_positive_count": f"{seller_pos}/{seller_total}",
        "seller_positive_rate": seller_rate,
        "buyer_positive_count": f"{buyer_pos}/{buyer_total}",
        "buyer_positive_rate": buyer_rate,
    }
