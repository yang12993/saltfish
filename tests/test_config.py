"""Tests for config.py and watchlist.yaml validation."""

from pathlib import Path

import pytest

from saltfish.config import (
    AccountConfig,
    AppConfig,
    BrowserConfig,
    GuardConfig,
    NotificationConfig,
    ScrapingConfig,
    StorageConfig,
    clear_wecom_bot_url,
    load_config,
    load_watchlist,
    load_wecom_bot_url,
    mask_webhook_url,
    save_wecom_bot_url,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_load_real_config_and_watchlist() -> None:
    cfg = load_config(REPO_ROOT / "config.yaml", root_dir=REPO_ROOT)
    assert cfg.browser.channel == "chrome"
    assert cfg.browser.no_proxy is True
    assert cfg.accounts.strategy == "auto"
    assert cfg.scraping.fetch_seller_profile is True
    assert cfg.guard.failure_threshold == 2
    assert cfg.storage.db_path == (REPO_ROOT / "data/saltfish.db").resolve()

    example_tasks = load_watchlist(REPO_ROOT / "watchlist.example.yaml")
    assert len(example_tasks) >= 1
    assert example_tasks[0].id
    assert example_tasks[0].keyword
    assert example_tasks[0].decision_mode in ("ai", "keyword")

    local_watchlist = REPO_ROOT / "watchlist.yaml"
    if local_watchlist.exists():
        tasks = load_watchlist(local_watchlist)
        assert len(tasks) >= 1
        assert tasks[0].id
        assert tasks[0].keyword
        assert tasks[0].decision_mode in ("ai", "keyword")


def test_duplicate_task_id_raises(tmp_path: Path) -> None:
    wl = tmp_path / "watchlist.yaml"
    wl.write_text(
        """
tasks:
  - id: dup
    keyword: "a"
  - id: dup
    keyword: "b"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate task id"):
        load_watchlist(wl)


def test_invalid_price_range_and_decision_mode_raises(tmp_path: Path) -> None:
    wl = tmp_path / "watchlist.yaml"
    wl.write_text(
        """
tasks:
  - id: bad_price
    keyword: "camera"
    min_price: 5000
    max_price: 3000
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="min_price"):
        load_watchlist(wl)

    wl.write_text(
        """
tasks:
  - id: bad_mode
    keyword: "camera"
    decision_mode: "magic"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="decision_mode"):
        load_watchlist(wl)


def test_wecom_secret_persistence_and_masking(tmp_path: Path) -> None:
    app_cfg = AppConfig(
        root_dir=tmp_path,
        browser=BrowserConfig(),
        accounts=AccountConfig(),
        scraping=ScrapingConfig(),
        guard=GuardConfig(),
        storage=StorageConfig(),
        notification=NotificationConfig(wecom_bot_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=fallback1234"),
    )

    assert load_wecom_bot_url(app_cfg)[1] == "config.yaml"

    url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abcdef123456"
    save_wecom_bot_url(tmp_path, url)
    loaded, source = load_wecom_bot_url(app_cfg)
    assert loaded == url
    assert source == "secrets.json"
    assert mask_webhook_url(url) == "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=****3456"

    assert clear_wecom_bot_url(tmp_path) is True
    assert load_wecom_bot_url(app_cfg)[1] == "config.yaml"
