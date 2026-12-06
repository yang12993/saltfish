"""Tests for market price aggregation and deal positioning."""

from saltfish.market import build_market_reference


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
