"""Tests for zero-argument `saltfish apply` batch decision execution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from saltfish import cli
from saltfish.config import load_config
from saltfish.db import Database


def _setup_workspace(tmp_path: Path) -> tuple[Path, Database]:
    (tmp_path / "config.yaml").write_text("{}", encoding="utf-8")
    cfg = load_config(tmp_path / "config.yaml", root_dir=tmp_path)
    db = Database(cfg.storage.db_path)
    db.upsert_item(
        task_id="t1",
        item={
            "item_id": "1001",
            "title": "iPhone SE2",
            "price": 380.0,
            "price_raw": "380",
            "city": "深圳",
            "seller_id": "s1",
            "seller_nick": "个人卖家",
            "seller_tags": [],
            "item_url": "https://www.goofish.com/item?id=1001",
            "cover_url": "",
        },
        status="pending_review",
    )
    db.upsert_item(
        task_id="t1",
        item={
            "item_id": "1002",
            "title": "批发货",
            "price": 300.0,
            "price_raw": "300",
            "city": "深圳",
            "seller_id": "s_bad",
            "seller_nick": "批发商",
            "seller_tags": [],
            "item_url": "https://www.goofish.com/item?id=1002",
            "cover_url": "",
        },
        status="pending_review",
    )
    return tmp_path, db


def test_apply_missing_file_returns_nonzero(tmp_path: Path, capsys: Any) -> None:
    (tmp_path / "config.yaml").write_text("{}", encoding="utf-8")
    rc = cli.main(["--root", str(tmp_path), "apply"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False
    assert "not found" in out["error"]


def test_apply_marks_blacklist_notifications_and_archives(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    root, db = _setup_workspace(tmp_path)
    sent_calls: list[dict[str, Any]] = []

    def fake_dispatch(**kwargs: Any) -> dict[str, Any]:
        sent_calls.append(kwargs)
        return {
            "ok": True,
            "dry_run": kwargs.get("dry_run", False),
            "channels": [{"ok": True, "channel": "wecom", "dry_run": False, "error": ""}],
        }

    monkeypatch.setattr(cli, "dispatch_notifications", fake_dispatch)

    pending_path = root / "data" / "decisions" / "pending.json"
    pending_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.write_text(
        json.dumps(
            {
                "marks": [
                    {
                        "item_id": "1001",
                        "decision": "approved",
                        "reason": "美版无锁个人机",
                        "score": 8,
                    },
                    {
                        "item_id": "1002",
                        "decision": "rejected",
                        "reason": "职业批发商",
                        "score": 1,
                    },
                ],
                "blacklist": [
                    {"kind": "seller", "value": "s_bad", "reason": "职业机商"}
                ],
                "notifications": [
                    {
                        "item_id": "1001",
                        "title": "¥380 SE2",
                        "message": "美版无锁个人机",
                        "url": "https://www.goofish.com/item?id=1001",
                        "score": 8,
                        "inquiry_script": "请问是否官方无锁且支持还原？",
                        "bargain_script": "诚心要350包邮可以吗？",
                    },
                    {
                        "title": "系统告警测试",
                        "message": "仅用于测试 alert 不写入 recommended.md",
                        "alert": True,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    rc = cli.main(["--root", str(root), "apply"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["marks_applied"] == 2
    assert out["blacklist_added"] == 1
    assert out["notifications_sent"] == 2
    assert not pending_path.exists()
    assert Path(out["archived_to"]).exists()

    history = {row["item_id"]: row for row in db.list_history(limit=10)}
    assert history["1001"]["status"] == "notified"
    assert history["1001"]["agent_reason"] == "美版无锁个人机"
    assert history["1001"]["agent_score"] == 8
    assert history["1002"]["status"] == "rejected"
    assert history["1002"]["agent_reason"] == "职业批发商"
    assert history["1002"]["agent_score"] == 1

    bl = db.list_blacklist(kind="seller")
    assert any(row["value"] == "s_bad" for row in bl)

    assert len(sent_calls) == 2
    assert sent_calls[0]["inquiry_script"] == "请问是否官方无锁且支持还原？"
    assert sent_calls[0]["bargain_script"] == "诚心要350包邮可以吗？"
    assert sent_calls[0]["scripts_mode"] == "inline"
    alerts_log = root / "data" / "alerts" / "recommended.md"
    assert alerts_log.exists()
    log_text = alerts_log.read_text(encoding="utf-8")
    assert "¥380 SE2" in log_text
    assert "<details>" in log_text
    assert "请问是否官方无锁且支持还原？" in log_text
    assert "诚心要350包邮可以吗？" in log_text
    assert "系统告警测试" not in log_text


def test_apply_skips_sold_item_and_fails_open_when_unchecked(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    root, db = _setup_workspace(tmp_path)
    (root / "config.yaml").write_text(
        "notification:\n  verify_available_before_notify: true\n",
        encoding="utf-8",
    )
    db.upsert_item(
        task_id="t1",
        item={
            "item_id": "1003",
            "title": "SE2 未知状态",
            "price": 390.0,
            "price_raw": "390",
            "city": "深圳",
            "seller_id": "s3",
            "seller_nick": "卖家3",
            "seller_tags": [],
            "item_url": "https://www.goofish.com/item?id=1003",
            "cover_url": "",
        },
        status="pending_review",
    )

    sent_ids: list[str] = []

    def fake_dispatch(**kwargs: Any) -> dict[str, Any]:
        sent_ids.append(str(kwargs.get("url") or ""))
        return {"ok": True, "channels": []}

    def fake_check(_cfg: Any, urls: dict[str, str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for iid in urls:
            if iid == "1002":
                out[iid] = {"checked": True, "available": False, "item_status": 1, "item_status_str": "卖掉了", "reason": "item_status=1(卖掉了)"}
            elif iid == "1001":
                out[iid] = {"checked": True, "available": True, "item_status": 0, "item_status_str": "在线", "reason": "available"}
            else:
                out[iid] = {"checked": False, "available": True, "item_status": None, "item_status_str": "", "reason": "gate:login_required"}
        return out

    monkeypatch.setattr(cli, "dispatch_notifications", fake_dispatch)
    monkeypatch.setattr(cli, "check_items_availability", fake_check)

    pending_path = root / "data" / "decisions" / "pending.json"
    pending_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.write_text(
        json.dumps(
            {
                "marks": [
                    {"item_id": "1001", "decision": "approved", "reason": "在售好物", "score": 8},
                    {"item_id": "1002", "decision": "approved", "reason": "刚被拍走", "score": 8},
                    {"item_id": "1003", "decision": "approved", "reason": "网关失败放行", "score": 8},
                ],
                "blacklist": [],
                "notifications": [
                    {"item_id": "1001", "title": "¥380 SE2", "message": "ok", "url": "https://www.goofish.com/item?id=1001"},
                    {"item_id": "1002", "title": "¥300 已售", "message": "sold", "url": "https://www.goofish.com/item?id=1002"},
                    {"item_id": "1003", "title": "¥390 未检出", "message": "failopen", "url": "https://www.goofish.com/item?id=1003"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    rc = cli.main(["--root", str(root), "apply"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["notifications_sent"] == 2
    assert out["notifications_skipped_unavailable"] == 1
    assert out["skipped_unavailable"][0]["item_id"] == "1002"

    # 1002 must NOT be dispatched and must be marked expired/filtered_out in DB
    assert not any("1002" in u for u in sent_ids)
    assert any("1001" in u for u in sent_ids)
    assert any("1003" in u for u in sent_ids)
    sold_row = db.get_item("1002")
    assert sold_row is not None
    assert sold_row["status"] == "filtered_out"
    assert sold_row["followup_status"] == "expired"


def test_apply_and_notify_respect_min_notify_score_while_persisting_scripts(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    root, db = _setup_workspace(tmp_path)
    (root / "config.yaml").write_text(
        "notification:\n  min_notify_score: 8\n",
        encoding="utf-8",
    )
    sent_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        cli,
        "dispatch_notifications",
        lambda **kwargs: sent_calls.append(kwargs) or {"ok": True, "channels": []},
    )

    pending_path = root / "data" / "decisions" / "pending.json"
    pending_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.write_text(
        json.dumps(
            {
                "marks": [
                    {"item_id": "1001", "decision": "approved", "reason": "8分好物", "score": 8},
                    {"item_id": "1002", "decision": "approved", "reason": "7分一般备选", "score": 7},
                ],
                "blacklist": [],
                "notifications": [
                    {
                        "item_id": "1001",
                        "title": "¥380 8分推荐",
                        "message": "推送到企微",
                        "url": "https://www.goofish.com/item?id=1001",
                        "score": 8,
                    },
                    {
                        "item_id": "1002",
                        "title": "¥300 7分备选",
                        "message": "仅留 Web 工作台",
                        "url": "https://www.goofish.com/item?id=1002",
                        "score": 7,
                        "inquiry_script": "请问有没有拆修过？",
                        "bargain_script": "280可以出吗？",
                    },
                    {
                        "title": "风控告警",
                        "message": "需要扫码",
                        "alert": True,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    rc = cli.main(["--root", str(root), "apply"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["notifications_sent"] == 2
    assert out["notifications_skipped_low_score"] == 1
    assert out["skipped_low_score"][0]["item_id"] == "1002"
    assert out["skipped_low_score"][0]["score"] == 7

    # Only 1001 (score=8) and alert=True were pushed
    assert len(sent_calls) == 2
    assert any(c.get("alert") for c in sent_calls)
    assert any("1001" in str(c.get("url")) for c in sent_calls)
    assert not any("1002" in str(c.get("url")) for c in sent_calls)

    # 1002 remains approved (in Web UI) with scripts persisted, and not marked notified
    row_7 = db.get_item("1002")
    assert row_7 is not None
    assert row_7["status"] == "approved"
    assert row_7["notified_at"] == ""
    assert row_7["inquiry_script"] == "请问有没有拆修过？"
    assert row_7["bargain_script"] == "280可以出吗？"

    # Also test direct `saltfish notify` gate when score is resolved from DB
    capsys.readouterr()
    rc_notify = cli.main(
        [
            "--root",
            str(root),
            "notify",
            "--item-id",
            "1002",
            "--title",
            "7分测试",
            "--message",
            "应被拦截",
        ]
    )
    assert rc_notify == 0
    notify_out = json.loads(capsys.readouterr().out)
    assert notify_out["skipped_low_score"] is True
    assert len(sent_calls) == 2
