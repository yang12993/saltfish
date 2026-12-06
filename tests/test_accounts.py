"""Tests for secondary account state import, normalization, and session plan routing."""

import json
from pathlib import Path

from saltfish.accounts import (
    import_cookie_header,
    import_state_file,
    load_cookies_from_state_file,
    parse_cookie_header,
    resolve_session_plan,
)
from saltfish.config import (
    AccountConfig,
    AppConfig,
    BrowserConfig,
    GuardConfig,
    NotificationConfig,
    ScrapingConfig,
    StorageConfig,
    WatchTask,
)


def _make_app_config(root: Path, strategy: str = "auto") -> AppConfig:
    return AppConfig(
        root_dir=root,
        browser=BrowserConfig(profile_dir=root / "data/chrome-profile"),
        accounts=AccountConfig(strategy=strategy, accounts_dir=root / "data/accounts"),
        scraping=ScrapingConfig(),
        guard=GuardConfig(),
        storage=StorageConfig(
            db_path=root / "data/saltfish.db",
            candidates_dir=root / "data/candidates",
            alerts_log=root / "data/alerts/recommended.md",
        ),
        notification=NotificationConfig(),
    )


def test_import_extension_snapshot_and_raw_array(tmp_path: Path) -> None:
    ext_file = tmp_path / "xianyu_state.json"
    ext_file.write_text(
        json.dumps(
            {
                "cookies": [
                    {
                        "name": "cookie2",
                        "value": "secret_val",
                        "domain": ".goofish.com",
                        "sameSite": "no_restriction",
                        "expirationDate": 1999999999,
                    }
                ],
                "env": {"navigator": {"userAgent": "Chrome"}},
            }
        ),
        encoding="utf-8",
    )

    info = import_state_file(ext_file, tmp_path / "data/accounts", name="alt_one")
    assert info["name"] == "alt_one"
    assert info["has_login_cookies"] is True

    loaded = load_cookies_from_state_file(Path(info["path"]))
    assert loaded[0]["sameSite"] == "None"
    assert loaded[0]["expires"] == 1999999999.0

    raw_file = tmp_path / "raw.json"
    raw_file.write_text(json.dumps([{"name": "cna", "value": "123"}]), encoding="utf-8")
    raw_cookies = load_cookies_from_state_file(raw_file)
    assert raw_cookies[0]["domain"] == ".goofish.com"


def test_resolve_session_plan_modes(tmp_path: Path) -> None:
    cfg = _make_app_config(tmp_path, strategy="auto")
    task = WatchTask(id="t1", name="t1", enabled=True, keyword="k")

    assert resolve_session_plan(task, cfg).mode == "guest"

    acct_dir = tmp_path / "data/accounts"
    acct_dir.mkdir(parents=True)
    f1 = acct_dir / "a1.json"
    f1.write_text('{"cookies":[{"name":"cookie2","value":"1"}]}', encoding="utf-8")

    plan_acct = resolve_session_plan(task, cfg)
    assert plan_acct.mode == "account_state"
    assert plan_acct.state_files == [f1]

    assert resolve_session_plan(task, cfg, force_guest=True).mode == "guest"


def test_parse_and_import_cookie_header(tmp_path: Path) -> None:
    raw_header = "Cookie: cna=abc; cookie2=xyz123; sgcookie=E100==; empty=;"
    parsed = parse_cookie_header(raw_header)
    assert len(parsed) == 4
    assert parsed[0] == {
        "name": "cna",
        "value": "abc",
        "domain": ".goofish.com",
        "path": "/",
        "secure": True,
    }
    assert parsed[2]["value"] == "E100=="

    info = import_cookie_header(raw_header, tmp_path / "data/accounts", name="default")
    assert info["name"] == "default"
    assert info["cookie_count"] == 4
    assert info["has_login_cookies"] is True
