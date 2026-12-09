"""Integration tests for Saltfish FastAPI backend, auth, config persistence, and DB migration."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from saltfish import cli
from saltfish.config import load_config, load_watchlist
from saltfish.db import Database
from saltfish.web.app import create_app


def _make_workspace(tmp_path: Path) -> Path:
    (tmp_path / "config.yaml").write_text(
        """
accounts:
  strategy: auto
  accounts_dir: data/accounts
  cooldown_sec: 300
scraping:
  max_pages_per_task: 1
  max_detail_per_task: 6
notification:
  windows_toast: true
  wecom_scripts_mode: inline
""",
        encoding="utf-8",
    )
    (tmp_path / "watchlist.yaml").write_text(
        """
tasks:
  - id: se3-test
    name: "iPhone SE3 测试"
    enabled: true
    keyword: "iphone se3"
    min_price: 450
    max_price: 780
    personal_only: true
    decision_mode: ai
    must_include_any:
      - "se3"
    exclude_words:
      - "有锁"
    ai_criteria: |
      1. 必须官方无锁
      2. 个人闲置优先
""",
        encoding="utf-8",
    )

    cfg = load_config(tmp_path / "config.yaml", root_dir=tmp_path)
    db = Database(cfg.storage.db_path)

    img_dir = cfg.storage.candidates_dir / "20261206_100000" / "9001"
    img_dir.mkdir(parents=True, exist_ok=True)
    img_file = img_dir / "img_1.jpg"
    img_file.write_bytes(b"\xff\xd8\xff\xe0TESTJPEG")

    db.upsert_item(
        task_id="se3-test",
        item={
            "item_id": "9001",
            "title": "iPhone SE3 64G 美版无锁",
            "price": 560.0,
            "price_raw": "560",
            "city": "上海",
            "seller_id": "seller_9001",
            "seller_nick": "个人测试卖家",
            "seller_tags": ["包邮"],
            "item_url": "https://www.goofish.com/item?id=9001",
            "cover_url": "https://img.alicdn.com/cover.jpg",
        },
        status="pending_review",
        detail={"desc": "纯自用电池95", "publish_time": "10分钟前", "want_count": 3},
        market={
            "baseline_median": 620.0,
            "diff_vs_median_pct": -9.7,
            "position_label": "低于中位价",
            "current": {"count": 10, "median": 610.0},
            "history": {"count": 50, "median": 620.0},
        },
        seller_profile={
            "head": {"display_name": "个人测试卖家", "seller_credit": "卖家信用极好", "item_count": 2},
            "reputation": {"positive_rate": 100},
            "items": [{"item_id": "9001", "title": "SE3", "price": "560", "status": "在售"}],
        },
        local_images=[str(img_file)],
    )
    db.mark_decision("9001", "approved", "成色好且低于中位价", score=9, task_id="se3-test")
    db.mark_notified(
        "9001",
        task_id="se3-test",
        inquiry_script="请问是美版官方无锁吗？可不可以看下关于本机界面？",
        bargain_script="诚心想要，530 包邮今天直接拍下可以吗？",
    )
    return tmp_path


def _authed_client(tmp_path: Path, *, dist_dir: Path | None = None) -> TestClient:
    app = create_app(tmp_path, dist_dir=dist_dir)
    client = TestClient(app)
    res = client.post("/api/auth/setup", json={"password": "my-secret-pass"})
    assert res.status_code == 200
    return client


def test_auth_lifecycle_and_protection(tmp_path: Path) -> None:
    root = _make_workspace(tmp_path)
    app = create_app(root)
    client = TestClient(app)

    # Unauthenticated access blocked
    assert client.get("/api/deals").status_code == 401
    assert client.get("/api/tasks").status_code == 401

    st = client.get("/api/auth/status").json()
    assert st == {"initialized": False, "authenticated": False}

    # Too short password rejected
    assert client.post("/api/auth/setup", json={"password": "12"}).status_code == 400

    # Setup initializes password and logs in
    setup_res = client.post("/api/auth/setup", json={"password": "pass1234"})
    assert setup_res.status_code == 200
    assert client.get("/api/auth/status").json() == {"initialized": True, "authenticated": True}
    assert client.get("/api/deals").status_code == 200

    # Second setup refused
    assert client.post("/api/auth/setup", json={"password": "other123"}).status_code == 409

    # Logout clears session
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/deals").status_code == 401

    # Wrong password rejected
    assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401

    # Correct login succeeds & change password invalidates old tokens
    assert client.post("/api/auth/login", json={"password": "pass1234"}).status_code == 200
    old_cookie = dict(client.cookies)
    assert (
        client.post(
            "/api/auth/change-password",
            json={"current_password": "pass1234", "new_password": "newpass5678"},
        ).status_code
        == 200
    )
    assert client.get("/api/deals").status_code == 200

    # Old cookie token version should be rejected
    stale_client = TestClient(app)
    stale_client.cookies.update(old_cookie)
    assert stale_client.get("/api/deals").status_code == 401


def test_deals_followup_scripts_images_and_blacklist(tmp_path: Path) -> None:
    root = _make_workspace(tmp_path)
    client = _authed_client(root)

    res = client.get("/api/deals")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    deal = data["items"][0]
    assert deal["item_id"] == "9001"
    assert "请问是美版官方无锁吗" in deal["inquiry_script"]
    assert "530" in deal["bargain_script"]
    assert deal["mobile_url"].startswith("https://pages.goofish.com/sharexy")
    assert len(deal["image_urls"]) == 1

    # Image serving works & traversal blocked
    img_res = client.get(deal["image_urls"][0])
    assert img_res.status_code == 200
    assert b"TESTJPEG" in img_res.content
    assert client.get("/api/images/%2e%2e/%2e%2e/secrets.json").status_code == 404

    # Followup status & note update
    patch_res = client.patch(
        "/api/deals/9001/followup",
        json={"followup_status": "bargaining", "user_note": "卖家已读，等回复"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["followup_status"] == "bargaining"

    detail_res = client.get("/api/deals/9001")
    assert detail_res.status_code == 200
    assert detail_res.json()["user_note"] == "卖家已读，等回复"
    assert detail_res.json()["detail"]["desc"] == "纯自用电池95"

    # Blacklist seller and dismiss items
    bl_res = client.post(
        "/api/deals/9001/blacklist-seller",
        json={"reason": "实为翻新商家", "dismiss_items": True},
    )
    assert bl_res.status_code == 200
    assert bl_res.json()["blacklisted_value"] == "seller_9001"
    assert bl_res.json()["dismissed_count"] == 1

    refreshed = client.get("/api/deals/9001").json()
    assert refreshed["followup_status"] == "dismissed"
    assert refreshed["is_blacklisted"] is True

    # followup_status=active hides dismissed/expired items while all history still returns them
    assert client.get("/api/deals?followup_status=active").json()["total"] == 0
    assert client.get("/api/deals").json()["total"] == 1


def test_tasks_crud_round_trip(tmp_path: Path) -> None:
    root = _make_workspace(tmp_path)
    client = _authed_client(root)

    assert len(client.get("/api/tasks").json()["tasks"]) == 1

    create_res = client.post(
        "/api/tasks",
        json={
            "id": "se2-test",
            "name": "SE2 外版",
            "enabled": True,
            "keyword": "iphone se2",
            "min_price": 250,
            "max_price": 480,
            "personal_only": True,
            "exclude_words": ["卡贴", "有锁"],
            "ai_criteria": "1. 必须外版\n2. 仅换电池可接受",
        },
    )
    assert create_res.status_code == 201
    assert len(load_watchlist(root / "watchlist.yaml")) == 2

    assert client.patch("/api/tasks/se2-test/toggle", json={"enabled": False}).status_code == 200
    tasks = {t.id: t for t in load_watchlist(root / "watchlist.yaml")}
    assert tasks["se2-test"].enabled is False

    upd_res = client.put(
        "/api/tasks/se2-test",
        json={
            "id": "se2-test",
            "name": "SE2 外版更新",
            "enabled": True,
            "keyword": "iphone se2",
            "min_price": 260,
            "max_price": 460,
            "exclude_words": ["卡贴", "有锁", "不开机"],
            "ai_criteria": "新标准",
        },
    )
    assert upd_res.status_code == 200
    tasks = {t.id: t for t in load_watchlist(root / "watchlist.yaml")}
    assert tasks["se2-test"].max_price == 460.0
    assert "不开机" in tasks["se2-test"].exclude_words

    assert client.delete("/api/tasks/se2-test").status_code == 200
    assert len(load_watchlist(root / "watchlist.yaml")) == 1


def test_accounts_no_cookie_leak_and_risk_and_settings(tmp_path: Path) -> None:
    root = _make_workspace(tmp_path)
    client = _authed_client(root)

    # Import JSON account & ensure raw cookie secret never leaks
    secret_cookie_val = "SECRET_UNB_TOKEN_DO_NOT_LEAK"
    imp_res = client.post(
        "/api/accounts/import-json",
        json={
            "name": "alt1",
            "raw_json": json.dumps(
                {
                    "cookies": [
                        {"name": "cookie2", "value": secret_cookie_val, "domain": ".goofish.com"},
                        {"name": "unb", "value": "123456", "domain": ".goofish.com"},
                    ]
                }
            ),
        },
    )
    assert imp_res.status_code == 200
    assert imp_res.json()["has_login_cookies"] is True
    assert secret_cookie_val not in imp_res.text

    list_res = client.get("/api/accounts")
    assert list_res.status_code == 200
    assert secret_cookie_val not in list_res.text
    assert list_res.json()["accounts"][0]["name"] == "alt1"

    # Import header
    hdr_res = client.post(
        "/api/accounts/import-header",
        json={"name": "alt2", "header": f"cookie2={secret_cookie_val}; _tb_token_=abc"},
    )
    assert hdr_res.status_code == 200
    assert secret_cookie_val not in hdr_res.text

    assert client.delete("/api/accounts/alt2").status_code == 200

    # Risk: blacklist + guard reset
    assert (
        client.post(
            "/api/blacklist", json={"kind": "item", "value": "8888", "reason": "骗子"}
        ).status_code
        == 200
    )
    assert len(client.get("/api/blacklist?kind=item").json()["items"]) == 1
    assert client.delete("/api/blacklist?kind=item&value=8888").status_code == 200
    assert client.post("/api/guard/reset", json={}).status_code == 200

    # Settings: update config + WeCom bind/mask/unbind
    upd = client.put(
        "/api/settings",
        json={"notification": {"wecom_scripts_mode": "split", "windows_toast": False}},
    )
    assert upd.status_code == 200
    assert upd.json()["settings"]["notification"]["wecom_scripts_mode"] == "split"
    assert upd.json()["settings"]["notification"]["windows_toast"] is False

    secret_key = "11112222-3333-4444-5555-666677778888"
    bind = client.post(
        "/api/settings/wecom/bind",
        json={"url": f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={secret_key}", "test": False},
    )
    assert bind.status_code == 200
    assert secret_key not in bind.text
    assert "****8888" in bind.json()["masked_url"]

    st = client.get("/api/settings")
    assert st.json()["notification"]["wecom_bound"] is True
    assert secret_key not in st.text

    assert client.delete("/api/settings/wecom").status_code == 200
    assert client.get("/api/settings").json()["notification"]["wecom_bound"] is False


def test_apply_persists_scripts_and_spa_fallback(tmp_path: Path, monkeypatch: Any) -> None:
    root = _make_workspace(tmp_path)
    cfg = load_config(root / "config.yaml", root_dir=root)
    db = Database(cfg.storage.db_path)
    db.upsert_item(
        task_id="se3-test",
        item={
            "item_id": "9002",
            "title": "SE3 128G 日版",
            "price": 720.0,
            "price_raw": "720",
            "city": "北京",
            "seller_id": "s_9002",
            "seller_nick": "北京卖家",
            "seller_tags": [],
            "item_url": "https://www.goofish.com/item?id=9002",
            "cover_url": "",
        },
        status="pending_review",
    )

    monkeypatch.setattr(
        cli,
        "dispatch_notifications",
        lambda **kwargs: {"ok": True, "channels": []},
    )
    pending = root / "data" / "decisions" / "pending.json"
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.write_text(
        json.dumps(
            {
                "marks": [{"item_id": "9002", "decision": "approved", "reason": "ok", "score": 8}],
                "blacklist": [],
                "notifications": [
                    {
                        "item_id": "9002",
                        "title": "¥720 SE3 128G",
                        "message": "日版个人机",
                        "url": "https://www.goofish.com/item?id=9002",
                        "score": 8,
                        "inquiry_script": "请问有没有拆修过？能提供型号截图吗？",
                        "bargain_script": "680 顺丰到付能出吗？",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert cli.main(["--root", str(root), "apply"]) == 0
    item_9002 = db.get_item("9002")
    assert item_9002 is not None
    assert "型号截图" in item_9002["inquiry_script"]
    assert "680" in item_9002["bargain_script"]
    assert item_9002["notified_at"] != ""

    # Test DB migration on an older DB without new columns
    legacy_db_path = tmp_path / "legacy.db"
    with sqlite3.connect(legacy_db_path) as conn:
        conn.execute(
            """
            CREATE TABLE items (
                item_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                price REAL,
                price_raw TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                seller_nick TEXT NOT NULL DEFAULT '',
                seller_tags_json TEXT NOT NULL DEFAULT '[]',
                item_url TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending_review',
                filter_reason TEXT NOT NULL DEFAULT '',
                agent_reason TEXT NOT NULL DEFAULT '',
                agent_score INTEGER,
                detail_json TEXT NOT NULL DEFAULT '{}',
                local_images_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (task_id, item_id)
            )
            """
        )
    migrated = Database(legacy_db_path)
    with sqlite3.connect(legacy_db_path) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(items)").fetchall()}
    assert {"inquiry_script", "bargain_script", "followup_status", "user_note", "notified_at"} <= cols
    assert migrated.get_deal_counts()["recommended_total"] == 0

    # Test SPA fallback serving built index.html
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>SALTFISH_SPA</body></html>", encoding="utf-8")
    client = _authed_client(root, dist_dir=dist_dir)
    spa_res = client.get("/deals")
    assert spa_res.status_code == 200
    assert "SALTFISH_SPA" in spa_res.text


def test_docker_cross_os_image_paths_and_bind_mount_write_fallback(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import errno
    from saltfish.config import save_config_sections, save_watchlist
    from saltfish.web.routers.deals import _to_image_urls

    # 1. Cross-OS path resolution (Windows host path stored in DB, served inside Linux container candidates_dir)
    candidates_dir = tmp_path / "app_data" / "candidates"
    target_img = candidates_dir / "20261206_100000" / "9001" / "img_1.jpg"
    target_img.parent.mkdir(parents=True, exist_ok=True)
    target_img.write_bytes(b"\xff\xd8\xff\xe0JPG")

    urls = _to_image_urls(
        [r"D:\develop\loaf\saltfish\data\candidates\20261206_100000\9001\img_1.jpg"],
        candidates_dir,
    )
    assert urls == ["/api/images/20261206_100000/9001/img_1.jpg"]

    # 2. Docker single-file bind-mount EBUSY fallback in save_watchlist and save_config_sections
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    root = _make_workspace(ws_dir)
    orig_replace = Path.replace

    def fake_replace(self: Path, target: Path) -> Path:
        if self.suffix == ".tmp" and target.name in ("watchlist.yaml", "config.yaml"):
            raise OSError(errno.EBUSY, "Device or resource busy")
        return orig_replace(self, target)

    monkeypatch.setattr(Path, "replace", fake_replace)

    tasks = load_watchlist(root / "watchlist.yaml")
    save_watchlist(root / "watchlist.yaml", tasks)
    assert len(load_watchlist(root / "watchlist.yaml")) == 1

    updated_cfg = save_config_sections(
        root / "config.yaml",
        {"notification": {"wecom_scripts_mode": "log_only"}},
        root_dir=root,
    )
    assert updated_cfg.notification.wecom_scripts_mode == "log_only"


def test_deal_detail_mapping_sync_images_and_cache_cleanup(tmp_path: Path, monkeypatch: Any) -> None:
    import os
    import time

    root = _make_workspace(tmp_path)
    db = Database(root / "data/saltfish.db")

    # Seed one notified item with only 1 cached image out of 3 real detail.images + seller sold history
    run_old_dir = root / "data/candidates/20250101_010101"
    protected_dir = run_old_dir / "7001"
    rejected_dir = run_old_dir / "7002"
    protected_dir.mkdir(parents=True, exist_ok=True)
    rejected_dir.mkdir(parents=True, exist_ok=True)
    p_img = protected_dir / "img_1.jpg"
    r_img = rejected_dir / "img_1.jpg"
    p_img.write_bytes(b"\xff\xd8\xff\xe0" + b"p" * 4096)
    r_img.write_bytes(b"\xff\xd8\xff\xe0" + b"r" * 4096)

    old_ts = time.time() - 30 * 86400
    for target in (p_img, protected_dir, r_img, rejected_dir, run_old_dir):
        os.utime(target, (old_ts, old_ts))

    db.upsert_item(
        task_id="se3",
        item={
            "item_id": "7001",
            "title": "iPhone SE2 红色 64G 美版",
            "price": 375.0,
            "price_raw": "375",
            "city": "成都",
            "seller_id": "18097944",
            "seller_nick": "卖家A",
            "item_url": "https://www.goofish.com/item?id=7001",
        },
        status="notified",
        detail={
            "description": "这是完整的卖家原文描述内容",
            "images": [
                "https://img.example.com/1.jpg",
                "https://img.example.com/2.jpg",
                "https://img.example.com/3.jpg",
            ],
            "publish_time": "2026-12-07 20:00",
            "want_count": 3,
        },
        seller_profile={
            "head": {"display_name": "卖家A", "seller_credit": "信用极好"},
            "reputation": {"seller_positive_count": "8/8", "seller_positive_rate": "100.0%"},
            "items": [
                {"item_id": "1", "title": "古钱币", "price": "40", "status": "在售"},
                {"item_id": "2", "title": "出两台苹果se2", "price": "850", "status": "已售"},
                {"item_id": "3", "title": "闲置苹果se2 64G", "price": "460", "status": "已售"},
            ],
            "ratings": [{"role_tag": "买家", "rate_text": "好评", "feedback": "不错"}],
        },
        local_images=[str(p_img)],
    )
    db.upsert_item(
        task_id="se3",
        item={"item_id": "7002", "title": "淘汰品", "price": 999.0},
        status="rejected",
        local_images=[str(r_img)],
    )

    client = _authed_client(root)

    # 1. Verify detail.desc, detail.image_urls, counts, and seller_summary.stats
    detail_res = client.get("/api/deals/7001?task_id=se3")
    assert detail_res.status_code == 200
    body = detail_res.json()
    assert body["detail"]["desc"] == "这是完整的卖家原文描述内容"
    assert len(body["detail"]["image_urls"]) == 3
    assert body["total_image_count"] == 3
    assert body["cached_image_count"] == 1
    assert body["seller_summary"]["stats"]["digital_sold_count"] == 2
    assert body["seller_summary"]["reputation"]["seller_positive_rate"] == "100.0%"

    # 2. Verify POST /api/deals/7001/sync-images backfills all 3 images
    def fake_download(urls: list[str], dest_dir: Path, max_images: int, **kwargs: Any) -> list[str]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for idx, _ in enumerate(urls[:max_images], start=1):
            f = dest_dir / f"img_{idx}.jpg"
            f.write_bytes(b"\xff\xd8\xff\xe0" + b"s" * 3000)
            out.append(str(f.resolve()))
        return out

    monkeypatch.setattr("saltfish.web.routers.deals._download_images", fake_download)
    sync_res = client.post("/api/deals/7001/sync-images?task_id=se3")
    assert sync_res.status_code == 200
    sync_body = sync_res.json()
    assert sync_body["cached_image_count"] == 3
    assert sync_body["total_image_count"] == 3
    assert len(sync_body["image_urls"]) == 3

    # 3. Verify cache cleanup deletes expired rejected dir (7002) while keeping synced protected images (7001)
    # Restore 7001 back to protected_dir before testing cleanup protection
    db.update_local_images("7001", [str(p_img)], task_id="se3")
    cl_res = client.post("/api/settings/cleanup-cache", json={"days": 14, "dry_run": False})
    assert cl_res.status_code == 200
    cl_body = cl_res.json()
    assert cl_body["result"]["removed_dirs"] >= 1
    assert not rejected_dir.exists()
    assert p_img.exists()

    # 4. Verify POST /api/deals/7001/run-ocr persists ocr_summary & OCR settings/task profile round-trip
    monkeypatch.setattr(
        "saltfish.web.routers.deals.analyze_item_images_ocr",
        lambda *a, **k: {
            "enabled": True,
            "engine_available": True,
            "profile": "apple_phone",
            "scanned_count": 1,
            "matched_reports": [{"image_index": 1, "image_name": "img_1.jpg", "report_type": "aisi_report"}],
            "model": "iPhone SE 2",
            "region": "LL/A(美国)",
            "lock_status": "无锁",
            "hard_reject": True,
            "hard_reject_reasons": ["显示屏异常(可能更换)"],
            "soft_warnings": [],
        },
    )
    ocr_res = client.post("/api/deals/7001/run-ocr?task_id=se3")
    assert ocr_res.status_code == 200
    assert ocr_res.json()["ocr_summary"]["hard_reject"] is True
    reloaded = client.get("/api/deals/7001?task_id=se3").json()
    assert reloaded["ocr_summary"]["region"] == "LL/A(美国)"

    set_ocr = client.put(
        "/api/settings",
        json={"ocr": {"enabled": True, "auto_filter_hard_defects": True, "strict_camera_defect": False}},
    )
    assert set_ocr.status_code == 200
    assert set_ocr.json()["settings"]["ocr"]["strict_camera_defect"] is False
