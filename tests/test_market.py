"""Tests for market price aggregation and deal positioning."""

from datetime import datetime

from saltfish.market import build_market_reference, rank_stage1_candidates


def test_build_market_reference_positions() -> None:
    hist = [3000.0, 3200.0, 3400.0, 3500.0, 3800.0]
    curr = [3100.0, 3300.0, 3600.0]

    steal = build_market_reference(
        keyword="a6400",
        item_price=2800.0,
        current_prices=curr,
        historical_prices=hist,
    )
    assert steal["baseline_median"] == 3400.0
    assert steal["diff_vs_median_pct"] == -17.6
    assert steal["position_label"] == "明显低价/疑似捡漏"

    high = build_market_reference(
        keyword="a6400",
        item_price=4000.0,
        current_prices=curr,
        historical_prices=hist,
    )
    assert high["position_label"] == "高于中位数"

    insufficient = build_market_reference(
        keyword="a6400",
        item_price=3000.0,
        current_prices=[],
        historical_prices=[],
    )
    assert insufficient["position_label"] == "样本不足"


def test_rank_stage1_candidates_prioritizes_high_value_and_demotes_dealers() -> None:
    hist = [300.0, 320.0, 350.0, 380.0, 420.0]  # P25=320, median=350
    now = datetime(2026, 12, 7, 23, 30)
    items = [
        {
            "item_id": "overpriced",
            "title": "苹果SE2 64G",
            "price": 460.0,
            "seller_tags": ["包邮"],
            "seller_nick": "普通卖家",
            "publish_time": "2026-12-01 10:00",
        },
        {
            "item_id": "dealer_bulk",
            "title": "出多台精品苹果SE2 美版无锁 询价报价",
            "price": 310.0,
            "seller_tags": ["信用极好"],
            "seller_nick": "数码小铺",
            "publish_time": "2026-12-07 23:20",
        },
        {
            "item_id": "clickbait_tiny",
            "title": "苹果SE2 64G 美版",
            "price": 100.0,  # < P25 * 0.6 (192)
            "seller_tags": [],
            "seller_nick": "路人",
            "publish_time": "2026-12-07 23:00",
        },
        {
            "item_id": "true_gem",
            "title": "个人自用苹果SE2 美版无锁 128G 爱思全绿",
            "price": 315.0,  # <= P25
            "seller_tags": ["信用极好", "包邮"],
            "seller_nick": "真个人",
            "publish_time": "2026-12-07 23:10",
        },
    ]

    ranked = rank_stage1_candidates(items, current_prices=hist, historical_prices=hist, now=now)
    assert [r["item"]["item_id"] for r in ranked][0] == "true_gem"
    assert ranked[0]["is_high_value"] is True
    assert ranked[0]["priority_score"] >= 70

    by_id = {r["item"]["item_id"]: r for r in ranked}
    assert by_id["dealer_bulk"]["is_high_value"] is False
    assert by_id["overpriced"]["is_high_value"] is False
    assert by_id["clickbait_tiny"]["is_high_value"] is False
    assert by_id["true_gem"]["priority_score"] > by_id["dealer_bulk"]["priority_score"]
