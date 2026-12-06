"""Tests for SQLite persistence, seller cache, price snapshots, blacklist, and guard."""

from datetime import datetime, timezone
from pathlib import Path

from saltfish.db import Database


def test_db_dedup_decisions_and_history(tmp_path: Path) -> None:
    db = Database(tmp_path / "saltfish.db")
    item = {
        "item_id": "10001",
        "title": "索尼 A6400 自用",
        "price": 3300.0,
        "price_raw": "3300",
        "city": "成都",
        "seller_id": "u999",
        "seller_nick": "张三",
        "seller_tags": ["信用极好"],
        "item_url": "https://www.goofish.com/item?id=10001",
        "cover_url": "https://img.alicdn.com/a.jpg",
    }

    assert db.is_seen("sony", "10001") is False
    db.upsert_item(task_id="sony", item=item, status="pending_review", filter_reason="ok")
    assert db.is_seen("sony", "10001") is True
    assert db.is_seen("other_task", "10001") is False

    assert db.mark_decision("10001", "approved", "个人一手且箱说全", score=9) == 1
    assert db.mark_notified("10001") == 1

    rows = db.list_history(status="notified", limit=10)
    assert len(rows) == 1
    assert rows[0]["seller_id"] == "u999"
    assert rows[0]["agent_score"] == 9


def test_seller_cache_ttl_and_price_snapshots_and_blacklist(tmp_path: Path) -> None:
    db = Database(tmp_path / "saltfish.db")

    db.save_seller_profile("seller_1", {"head": {"display_name": "玩家A"}}, now_ts=1000.0)
    assert db.get_cached_seller_profile("seller_1", ttl_sec=1800, now_ts=2000.0) is not None
    assert db.get_cached_seller_profile("seller_1", ttl_sec=1800, now_ts=3000.0) is None

    now_dt = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
    db.record_price_snapshots(
        keyword="a6400",
        items=[{"item_id": "1", "price": 3000}, {"item_id": "2", "price": 3500}],
        run_id="r1",
        snapshot_time="2026-12-04T10:00:00+00:00",
    )
    prices = db.load_recent_prices("a6400", days=30, now_dt=now_dt)
    assert sorted(prices) == [3000.0, 3500.0]

    db.add_blacklist("seller", "贩子号", reason="职业商家")
    blocked, reason = db.is_blacklisted(seller_nick="贩子号")
    assert blocked is True
    assert reason == "职业商家"
    assert db.remove_blacklist("seller", "贩子号") == 1
    assert db.is_blacklisted(seller_nick="贩子号")[0] is False
