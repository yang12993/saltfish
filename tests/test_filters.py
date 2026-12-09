"""Tests for Stage-1 deterministic hard filters and ASCII boundary keyword rules."""

from saltfish.config import WatchTask
from saltfish.filters import (
    apply_detail_filters,
    apply_hard_filters,
    evaluate_keyword_rules,
    keyword_matches,
    parse_price,
)


def _make_task(**overrides) -> WatchTask:
    base = dict(
        id="t1",
        name="Test Task",
        enabled=True,
        keyword="sony a6400",
        min_price=2500.0,
        max_price=4500.0,
        must_include_any=["a6400", "6400"],
        must_include_all=["索尼"],
        exclude_words=["定金", "维修"],
        exclude_seller_tags=["商家"],
        cities=["上海", "杭州"],
    )
    base.update(overrides)
    return WatchTask(**base)


def test_parse_price_variants() -> None:
    assert parse_price("当前价¥3,299.50") == 3299.5
    assert parse_price("¥1.2万") == 12000.0
    assert parse_price(["¥", "2800"]) == 2800.0
    assert parse_price(1999) == 1999.0
    assert parse_price("面议") is None
    assert parse_price("") is None


def test_ascii_word_boundary_matching() -> None:
    assert keyword_matches("q1", "leica q1 95新") is True
    assert keyword_matches("q1", "q1r5 camera") is False
    assert keyword_matches("m4", "mac mini m4 16g") is True
    assert keyword_matches("m4", "m40 pro") is False
    assert keyword_matches("个人自用", "全新个人自用一台") is True


def test_apply_hard_filters_pass_and_rejects() -> None:
    task = _make_task()
    good = {
        "title": "个人自用 索尼 A6400 机身 95新",
        "price": 3400.0,
        "city": "上海 徐汇",
        "seller_nick": "小明",
        "seller_tags": ["芝麻信用极好"],
    }
    assert apply_hard_filters(good, task).passed is True

    assert apply_hard_filters({**good, "price": 2000.0}, task).reason.startswith("price_below_min")
    assert apply_hard_filters({**good, "price": 5000.0}, task).reason.startswith("price_above_max")
    assert apply_hard_filters({**good, "price": None, "price_raw": "面议"}, task).reason == "price_unparseable"
    assert apply_hard_filters({**good, "title": "索尼 A6400 维修机"}, task).reason == "exclude_word:维修"
    assert apply_hard_filters({**good, "seller_tags": ["商家认证"]}, task).reason == "exclude_seller_tag:商家"
    assert apply_hard_filters({**good, "title": "A6400 微单"}, task).reason == "missing_required:索尼"
    assert apply_hard_filters({**good, "title": "索尼 微单"}, task).reason == "missing_any_required"
    assert apply_hard_filters({**good, "city": "北京"}, task).reason == "city_mismatch:北京"


def test_evaluate_keyword_rules() -> None:
    res = evaluate_keyword_rules(["箱说全", "m4"], "mac mini m4 个人一手 箱说全")
    assert res["is_recommended"] is True
    assert res["matched_keywords"] == ["箱说全", "m4"]

    miss = evaluate_keyword_rules(["m4"], "mac mini m40")
    assert miss["is_recommended"] is False


def test_apply_hard_filters_rejects_unavailable_item() -> None:
    task = WatchTask(id="t1", name="t1", enabled=True, keyword="se2", min_price=200, max_price=500)
    res = apply_hard_filters(
        {
            "item_id": "1104607346208",
            "title": "苹果se2代",
            "price": 400.0,
            "is_available": False,
            "unavailable_reason": "item_status=1(卖掉了)",
        },
        task,
    )
    assert res.passed is False
    assert res.reason == "item_unavailable:item_status=1(卖掉了)"


def test_apply_detail_filters_catches_desc_exclude_and_price_range() -> None:
    task = WatchTask(
        id="se2",
        name="se2",
        enabled=True,
        keyword="iphone se2",
        min_price=250,
        max_price=480,
        exclude_words=["国行", "ch/a", "wifi机", "不可刷机"],
    )
    ok = apply_detail_filters(
        {"title": "苹果SE2 64G", "description": "美版无锁全原装，爱思全绿可随意还原", "price": 370.0},
        task,
    )
    assert ok.passed is True

    hit_desc = apply_detail_filters(
        {"title": "苹果SE2 64G", "description": "成色很好，国行64G自用", "price": 370.0},
        task,
    )
    assert hit_desc.passed is False
    assert hit_desc.reason == "detail_exclude_word:国行"

    hit_price = apply_detail_filters(
        {"title": "苹果SE2 64G", "description": "美版无锁", "price": 520.0},
        task,
    )
    assert hit_price.passed is False
    assert "detail_price_above_max" in hit_price.reason


def test_exclude_pickup_only_precise_matching_and_no_false_positives() -> None:
    task = WatchTask(
        id="se3",
        name="se3",
        enabled=True,
        keyword="iphone se3",
        min_price=300,
        max_price=800,
        exclude_pickup_only=True,
    )

    # Positive pickup-only rejections in Stage-1 title & Stage-2 description
    for bad_title in (
        "iPhone SE3 美版 64G 仅限自提",
        "苹果SE3 128G 仅自提不出外地",
        "美版SE3 仅面交 同城来拿",
        "个人自用SE3 不发快递",
        "iPhone SE3 不支持邮寄 只出自提",
    ):
        res = apply_hard_filters({"title": bad_title, "price": 580.0}, task)
        assert res.passed is False, f"Expected reject for {bad_title!r}"
        assert res.reason.startswith("pickup_only:")

    # Structured flag rejection
    res_flag = apply_hard_filters(
        {"title": "iPhone SE3 美版 64G", "price": 580.0, "pickup_only_flag": True, "pickup_only_reason": "field:onlySelfPickup"},
        task,
    )
    assert res_flag.passed is False
    assert res_flag.reason == "pickup_only:field:onlySelfPickup"

    # Stage-2 description pickup-only rejection
    res_desc = apply_detail_filters(
        {"title": "iPhone SE3 美版 64G", "description": "成色很好，仅支持面交，外地不发。", "price": 580.0},
        task,
    )
    assert res_desc.passed is False
    assert res_desc.reason.startswith("detail_pickup_only:")

    # No false positives on normal listings mentioning optional pickup or negated phrasing
    for ok_title, ok_desc in (
        ("iPhone SE3 64G 包邮，同城可自提", "支持自提，外地可顺丰邮寄"),
        ("个人自用 SE3 128G 优先自提", "本地自提优惠20，也可走闲鱼担保快递"),
        ("iPhone SE3 美版 64G", "不包邮，默认顺丰到付，非仅自提"),
        ("苹果 SE3 128G 自提优先", "外地可邮寄，不仅自提"),
    ):
        assert apply_hard_filters({"title": ok_title, "price": 580.0}, task).passed is True, ok_title
        assert apply_detail_filters({"title": ok_title, "description": ok_desc, "price": 580.0}, task).passed is True, ok_desc
