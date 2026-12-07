"""Tests for Goofish MTOP JSON parsers (search, detail, seller profile, reputation)."""

from saltfish.parser import (
    calculate_reputation,
    detect_mtop_block,
    evaluate_item_availability,
    extract_detail_info,
    extract_search_items,
    format_registration_days,
    parse_user_head,
    parse_user_items,
    parse_user_ratings,
)


def test_detect_mtop_block_and_reg_days() -> None:
    assert detect_mtop_block({"ret": ["RGV587_ERROR::SM::哎哟喂,被挤爆啦"]}) == "verification_required"
    assert detect_mtop_block({"ret": ["FAIL_SYS_SESSION_EXPIRED::Session过期"]}) == "login_required"
    assert detect_mtop_block({"ret": ["SUCCESS::调用成功"]}) is None
    assert format_registration_days(400) == "1年1个月"
    assert format_registration_days(20) == "20天"


def test_extract_search_items_nested_layout() -> None:
    payload = {
        "ret": ["SUCCESS::调用成功"],
        "data": {
            "resultList": [
                {
                    "data": {
                        "item": {
                            "main": {
                                "targetUrl": "fleamarket://item?id=99887766",
                                "clickParam": {"args": {"tag": "freeship", "wantNum": "18"}},
                                "exContent": {
                                    "itemId": "99887766",
                                    "title": "索尼 A6400 个人自用",
                                    "price": [{"text": "当前价"}, {"text": "¥"}, {"text": "3200"}],
                                    "oriPrice": "4500",
                                    "area": "杭州",
                                    "userNickName": "西湖卖家",
                                    "picUrl": "//img.alicdn.com/bao/uploaded/test.jpg",
                                    "fishTags": {"r1": {"tagList": [{"data": {"content": "验货宝"}}]}},
                                },
                            }
                        }
                    }
                },
                {
                    "data": {
                        "itemId": "11223344",
                        "title": "A6400 机身",
                        "price": ["3500.00"],
                        "city": "南京",
                        "pics": ["https://img.alicdn.com/pic2.jpg"],
                        "seller": {"nick": "南京同学", "userId": "u222"},
                        "tagList": ["芝麻信用极好"],
                    }
                },
            ]
        },
    }
    items = extract_search_items(payload)
    assert len(items) == 2
    assert items[0]["item_id"] == "99887766"
    assert items[0]["price"] == 3200.0
    assert items[0]["ori_price"] == "4500"
    assert items[0]["want_count"] == 18
    assert "包邮" in items[0]["seller_tags"]
    assert "验货宝" in items[0]["seller_tags"]
    assert items[0]["cover_url"] == "https://img.alicdn.com/bao/uploaded/test.jpg"
    assert items[0]["item_url"] == "https://www.goofish.com/item?id=99887766"
    assert items[1]["seller_id"] == "u222"


def test_extract_detail_info_and_seller_profile_parsers() -> None:
    fallback = {
        "item_id": "99887766",
        "title": "索尼 A6400",
        "price": 3200.0,
        "price_raw": "3200",
        "city": "杭州",
        "seller_id": "",
        "seller_nick": "西湖卖家",
        "seller_tags": [],
        "cover_url": "https://img.alicdn.com/c.jpg",
        "item_url": "https://www.goofish.com/item?id=99887766",
    }
    detail_payload = {
        "ret": ["SUCCESS::调用成功"],
        "data": {
            "itemDO": {
                "title": "索尼 A6400 95新 个人一手",
                "desc": "箱说齐全，快门三千，无拆无修。",
                "soldPrice": "3150",
                "imageInfos": [
                    {"url": "//img.alicdn.com/d1.jpg"},
                    {"url": "https://img.alicdn.com/d2.jpg"},
                ],
                "wantCnt": 12,
                "browseCnt": 240,
            },
            "sellerDO": {
                "sellerId": "888001",
                "nick": "西湖卖家",
                "userRegDay": 760,
                "zhimaLevelInfo": {"levelName": "信用极好"},
                "itemCount": 3,
                "userTagList": [{"text": "100%好评"}],
            },
        },
    }
    merged = extract_detail_info(detail_payload, fallback)
    assert merged["seller_id"] == "888001"
    assert merged["seller_credit"] == "信用极好"
    assert merged["seller_reg_duration"] == "2年1个月"
    assert merged["images"] == ["https://img.alicdn.com/d1.jpg", "https://img.alicdn.com/d2.jpg"]

    head = parse_user_head(
        {
            "data": {
                "module": {
                    "base": {
                        "displayName": "西湖卖家",
                        "introduction": "个人摄影爱好者",
                        "ylzTags": [
                            {"attributes": {"role": "seller"}, "text": "卖家信用极好"},
                            {"attributes": {"role": "buyer"}, "text": "买家信用优秀"},
                        ],
                    },
                    "tabs": {"item": {"number": 5}, "rate": {"number": 20}},
                }
            }
        }
    )
    assert head["display_name"] == "西湖卖家"
    assert head["seller_credit"] == "卖家信用极好"

    items = parse_user_items([{"cardData": {"id": "1", "title": "镜头", "priceInfo": {"price": "999"}, "itemStatus": 0}}])
    assert items[0]["status"] == "在售"

    ratings_raw = [
        {"cardData": {"rateId": "r1", "feedback": "很好的个人卖家", "rate": 1, "rateTagList": [{"text": "卖家评价"}]}},
        {"cardData": {"rateId": "r2", "feedback": "爽快买家", "rate": 1, "rateTagList": [{"text": "买家评价"}]}},
    ]
    parsed_ratings = parse_user_ratings(ratings_raw)
    assert parsed_ratings[0]["rate_text"] == "好评"
    rep = calculate_reputation(ratings_raw)
    assert rep["seller_positive_rate"] == "100.0%"
    assert rep["buyer_positive_rate"] == "100.0%"


def test_item_availability_detection_detail_and_dom() -> None:
    online = extract_detail_info(
        {
            "ret": ["SUCCESS::调用成功"],
            "data": {"itemDO": {"title": "SE2", "itemStatus": 0, "itemStatusStr": "在线"}},
        },
        {"item_id": "1"},
    )
    assert online["is_available"] is True
    assert online["item_status"] == 0
    assert online["item_status_str"] == "在线"

    sold = extract_detail_info(
        {
            "ret": ["SUCCESS::调用成功"],
            "data": {"itemDO": {"title": "SE2", "itemStatus": 1, "itemStatusStr": "卖掉了"}},
        },
        {"item_id": "1104607346208"},
    )
    assert sold["is_available"] is False
    assert sold["item_status"] == 1
    assert sold["item_status_str"] == "卖掉了"
    assert "item_status=1" in sold["unavailable_reason"]

    # DOM check: ignore sold markers below "为你推荐", catch before it
    ok_dom, _ = evaluate_item_availability(
        dom_text="¥400\n苹果se2\n为你推荐\n某相似商品\n卖掉了\n",
    )
    assert ok_dom is True

    sold_dom, reason_dom = evaluate_item_availability(
        dom_text="¥400\n苹果se2\n卖掉了\n为你推荐\n其他商品\n",
    )
    assert sold_dom is False
    assert reason_dom == "dom:卖掉了"


def test_seller_credit_skips_boolean_zhima_auth() -> None:
    res = extract_detail_info(
        {
            "ret": ["SUCCESS::调用成功"],
            "data": {
                "itemDO": {"title": "SE3", "itemStatus": 0},
                "sellerDO": {"nick": "测试卖家", "zhimaAuth": True},
            },
        },
        {"item_id": "2"},
    )
    assert res["seller_credit"] == ""
