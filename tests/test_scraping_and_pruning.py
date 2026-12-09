"""Tests for adaptive pagination novelty, price-drop rechecking, and sold-deal pruning."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from saltfish import cli
from saltfish.config import WatchTask, load_config
from saltfish.db import Database
from saltfish.parser import extract_detail_info
from saltfish.scraper import _evaluate_page_novelty
from saltfish.sold_pruner import prune_sold_deals


def test_price_drop_recheck_and_page_novelty(tmp_path: Path) -> None:
    db = Database(tmp_path / "saltfish.db")
    task = WatchTask(
        id="se3",
        name="SE3",
        enabled=True,
        keyword="iphone se3",
        min_price=450.0,
        max_price=780.0,
    )

    # Old price-above-max item -> eligible for recheck once dropped into budget
    db.upsert_item(
        task_id="se3",
        item={"item_id": "101", "title": "SE3 128G", "price": 820.0},
        status="filtered_out",
        filter_reason="price_above_max:820.0>780.0",
    )
    # Old keyword-excluded item -> NOT eligible even if price changed
    db.upsert_item(
        task_id="se3",
        item={"item_id": "102", "title": "SE3 国行", "price": 600.0},
        status="filtered_out",
        filter_reason="exclude_word:国行",
    )
    # Old notified item -> NOT eligible
    db.upsert_item(
        task_id="se3",
        item={"item_id": "103", "title": "SE3 美版", "price": 620.0},
        status="notified",
        filter_reason="ok",
    )

    assert db.should_recheck_price_drop("se3", "101", 750.0, min_price=450.0, max_price=780.0) is True
    assert db.should_recheck_price_drop("se3", "101", 790.0, min_price=450.0, max_price=780.0) is False
    assert db.should_recheck_price_drop("se3", "102", 590.0, min_price=450.0, max_price=780.0) is False
    assert db.should_recheck_price_drop("se3", "103", 590.0, min_price=450.0, max_price=780.0) is False

    # Page novelty: 101 dropped price (novel) + 104 unseen (novel) out of 4 items -> 50% >= 30%
    novel, total, ratio = _evaluate_page_novelty(
        [
            {"item_id": "101", "price": 750.0},
            {"item_id": "102", "price": 590.0},
            {"item_id": "103", "price": 580.0},
            {"item_id": "104", "price": 600.0},
        ],
        task=task,
        db=db,
        recheck_price_drops=True,
        seen_in_run=set(),
    )
    assert novel == 2
    assert total == 4
    assert ratio == 0.5


def test_structured_pickup_only_parser() -> None:
    detail = extract_detail_info(
        {
            "ret": ["SUCCESS::调用成功"],
            "data": {
                "itemDO": {
                    "title": "SE3 64G",
                    "itemStatus": 0,
                    "onlySelfPickup": True,
                }
            },
        },
        {"item_id": "501", "title": "SE3 64G"},
    )
    assert detail["pickup_only_flag"] is True
    assert detail["pickup_only_reason"] == "field:onlySelfPickup"


def test_prune_sold_deals_cooldown_expire_and_safe_image_cleanup(
    tmp_path: Path, monkeypatch: Any
) -> None:
    (tmp_path / "config.yaml").write_text(
        """
maintenance:
  auto_prune_sold_on_scan: true
  sold_check_interval_hours: 4.0
  sold_check_batch_size: 10
  cleanup_expired_images: true
""",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path / "config.yaml", root_dir=tmp_path)
    db = Database(cfg.storage.db_path)

    sold_dir = cfg.storage.candidates_dir / "20261208_100000" / "2001"
    avail_dir = cfg.storage.candidates_dir / "20261208_100000" / "2002"
    sold_dir.mkdir(parents=True, exist_ok=True)
    avail_dir.mkdir(parents=True, exist_ok=True)
    sold_img = sold_dir / "img_1.jpg"
    avail_img = avail_dir / "img_1.jpg"
    sold_img.write_bytes(b"\xff\xd8\xff\xe0" + b"a" * 4096)
    avail_img.write_bytes(b"\xff\xd8\xff\xe0" + b"b" * 4096)

    for iid, img_path in (("2001", sold_img), ("2002", avail_img), ("2003", None)):
        db.upsert_item(
            task_id="se3",
            item={
                "item_id": iid,
                "title": f"SE3 {iid}",
                "price": 600.0,
                "item_url": f"https://www.goofish.com/item?id={iid}",
            },
            status="notified",
            local_images=[str(img_path)] if img_path else [],
        )

    def fake_check(_cfg: Any, urls: dict[str, str], **_kwargs: Any) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for iid in urls:
            if iid == "2001":
                out[iid] = {"checked": True, "available": False, "reason": "item_status=1(卖掉了)"}
            elif iid == "2002":
                out[iid] = {"checked": True, "available": True, "reason": "available"}
            else:
                # Simulate gate fail-open: 2003 must remain active/unexpired
                out[iid] = {"checked": False, "available": True, "reason": "gate:verification_required"}
        return out

    monkeypatch.setattr("saltfish.sold_pruner.check_items_availability", fake_check)

    # First run with cooldown: executes and expires 2001, preserves 2002 & 2003
    res1 = prune_sold_deals(cfg, db, force=False, dry_run=False)
    assert res1["ran"] is True
    assert res1["checked"] == 2
    assert res1["marked_expired"] == 1
    assert res1["still_available"] == 1
    assert res1["skipped_unchecked"] == 1
    assert res1["gate_reason"] == "gate:verification_required"
    assert res1["removed_files"] == 1
    assert not sold_dir.exists()
    assert avail_img.exists()

    row_2001 = db.get_item("2001")
    row_2002 = db.get_item("2002")
    row_2003 = db.get_item("2003")
    assert row_2001 is not None and row_2001["followup_status"] == "expired"
    assert row_2001["local_images"] == []
    assert row_2001["availability_checked_at"] != ""
    assert row_2002 is not None and row_2002["followup_status"] == "to_contact"
    assert row_2002["availability_checked_at"] != ""
    assert row_2003 is not None and row_2003["followup_status"] == "to_contact"
    assert row_2003["availability_checked_at"] == ""

    # Second run immediately without force hits cooldown
    res2 = prune_sold_deals(cfg, db, force=False, dry_run=False)
    assert res2["ran"] is False
    assert res2["skipped_cooldown"] is True

    # CLI prune-sold --force --dry-run runs cleanly
    assert cli.main(["--root", str(tmp_path), "prune-sold", "--force", "--dry-run"]) == 0
