"""Unit tests for scraper image selection/retry helpers and seller profile summarization."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from saltfish.scraper import (
    _download_images,
    _select_image_urls,
    _stage2_slot_decision,
    _write_candidate_reports,
    summarize_seller_profile,
)


def test_select_image_urls_full_and_head_tail_balanced() -> None:
    urls = [f"https://img.example.com/{i}.jpg" for i in range(1, 10)]

    primary_all, fb_all = _select_image_urls(urls, 9)
    assert [idx for idx, _ in primary_all] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert fb_all == []

    primary_cap, fb_cap = _select_image_urls(urls, 4)
    # 2 from head (1, 2) + 2 from tail (8, 9) so 爱思/关于本机 tail images are kept
    assert [idx for idx, _ in primary_cap] == [1, 2, 8, 9]
    assert [idx for idx, _ in fb_cap] == [3, 4, 5, 6, 7]


def test_download_images_retries_and_backfills_on_failure(tmp_path: Path, monkeypatch: Any) -> None:
    attempts: dict[str, int] = {}

    class _FakeResp:
        status = 200
        headers = {"Content-Type": "image/jpeg"}

        def __init__(self, payload: bytes) -> None:
            self._payload = payload

        def read(self) -> bytes:
            return self._payload

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    class _FakeOpener:
        def open(self, req: Any, timeout: int = 15) -> _FakeResp:
            url = req.full_url
            attempts[url] = attempts.get(url, 0) + 1
            # img 2 fails permanently; img 5 fails once then succeeds on retry
            if url.endswith("/2.jpg"):
                raise RuntimeError("simulated timeout")
            if url.endswith("/5.jpg") and attempts[url] == 1:
                raise RuntimeError("transient error")
            return _FakeResp(b"\xff\xd8\xff\xe0" + b"x" * 3000)

    monkeypatch.setattr("saltfish.scraper.urllib.request.build_opener", lambda *a, **k: _FakeOpener())

    urls = [f"https://img.example.com/{i}.jpg" for i in range(1, 6)]
    logs: list[str] = []
    saved = _download_images(
        urls,
        tmp_path / "1104860897163",
        4,
        log_callback=logs.append,
        max_retries=2,
        retry_delay_sec=0.0,
    )
    names = [Path(p).name for p in saved]
    # Primary was [1, 2, 4, 5]; 2 failed so fallback [3] backfilled, and 5 succeeded on retry
    assert names == ["img_1.jpg", "img_3.jpg", "img_4.jpg", "img_5.jpg"]
    assert attempts["https://img.example.com/2.jpg"] == 2
    assert attempts["https://img.example.com/5.jpg"] == 2
    assert any("第 2 张失败" in line for line in logs)


def test_summarize_seller_profile_splits_selling_sold_and_negative_ratings() -> None:
    sp = {
        "items": [
            {"item_id": "1", "title": "帕萨特拆车件", "price": "140", "status": "在售"},
            {"item_id": "2", "title": "闲置 iPhone SE2 红色 64G", "price": "375", "status": "在售"},
            {"item_id": "3", "title": "出两台苹果se2 ID已退出", "price": "850", "status": "已售"},
            {"item_id": "4", "title": "闲置 小米手机 黑色 6+64G", "price": "208", "status": "已售"},
            {"item_id": "5", "title": "古钱币", "price": "45", "status": "已售"},
        ],
        "ratings": [
            {"role_tag": "买家", "rate_text": "好评", "feedback": "不错"},
            {"role_tag": "买家", "rate_text": "差评", "feedback": "屏幕换过非原装"},
        ],
    }
    stats = summarize_seller_profile(sp)
    assert stats["total_sampled"] == 5
    assert stats["selling_count"] == 2
    assert stats["sold_count"] == 3
    assert stats["digital_selling_count"] == 1
    assert stats["digital_sold_count"] == 2
    assert stats["negative_rating_count"] == 1
    assert stats["negative_ratings"][0]["rate_text"] == "差评"


def test_stage2_slot_decision_backfill_burst_overflow_and_hard_cap() -> None:
    # Backfill: 4 requests made, only 2 valid candidates (2 filtered out) -> still regular
    assert (
        _stage2_slot_decision(
            candidates_count=2,
            burst_used=0,
            detail_requests=4,
            is_high_value=False,
            regular_target=6,
            burst_extra=4,
            hard_req_limit=12,
        )
        == "regular"
    )
    # Regular target reached: high-value item triggers burst
    assert (
        _stage2_slot_decision(
            candidates_count=6,
            burst_used=1,
            detail_requests=8,
            is_high_value=True,
            regular_target=6,
            burst_extra=4,
            hard_req_limit=12,
        )
        == "burst"
    )
    # Regular target reached: normal item goes to overflow
    assert (
        _stage2_slot_decision(
            candidates_count=6,
            burst_used=1,
            detail_requests=8,
            is_high_value=False,
            regular_target=6,
            burst_extra=4,
            hard_req_limit=12,
        )
        == "overflow"
    )
    # Burst quota exhausted -> overflow even for high-value item
    assert (
        _stage2_slot_decision(
            candidates_count=10,
            burst_used=4,
            detail_requests=10,
            is_high_value=True,
            regular_target=6,
            burst_extra=4,
            hard_req_limit=12,
        )
        == "overflow"
    )
    # Hard request cap reached -> hard_cap stops immediately
    assert (
        _stage2_slot_decision(
            candidates_count=5,
            burst_used=0,
            detail_requests=12,
            is_high_value=True,
            regular_target=6,
            burst_extra=4,
            hard_req_limit=12,
        )
        == "hard_cap"
    )


def test_write_candidate_reports_includes_burst_badge_and_overflow_table(tmp_path: Path) -> None:
    _, md_path = _write_candidate_reports(
        tmp_path,
        "20261207_233500",
        candidates=[
            {
                "task_id": "se2",
                "task_name": "SE2 监控",
                "decision_mode": "ai",
                "item_id": "1001",
                "title": "个人美版 SE2 128G",
                "price": 320.0,
                "price_raw": "320",
                "city": "上海",
                "seller_nick": "个人卖家",
                "seller_id": "u1",
                "seller_tags": ["信用极好"],
                "item_url": "https://www.goofish.com/item?id=1001",
                "images": ["https://img.example.com/1.jpg"],
                "local_images": [],
                "priority_score": 76,
                "priority_reasons": ["≤行情P25(-12.0%)", "信用极好"],
                "is_burst_candidate": True,
            }
        ],
        overflow_items=[
            {
                "task_id": "se2",
                "item_id": "1009",
                "title": "普通SE2标价偏高",
                "price": 470.0,
                "price_raw": "470",
                "city": "北京",
                "item_url": "https://www.goofish.com/item?id=1009&extra=foo",
                "priority_score": 18,
                "is_high_value": False,
            }
        ],
        task_stats=[
            {
                "task_id": "se2",
                "stage1_passed": 10,
                "detail_requests": 9,
                "detail_filtered": 2,
                "candidates": 7,
                "burst_used": 1,
                "overflow_count": 1,
            }
        ],
    )
    text = md_path.read_text(encoding="utf-8")
    assert "[高价值弹性追加]" in text
    assert "初筛价值分" in text
    assert "未详查溢出清单" in text
    assert "https://www.goofish.com/item?id=1009" in text
