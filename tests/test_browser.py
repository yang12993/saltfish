"""Tests for CDP gate detection and cookie checks using a mock CDP client."""

from pathlib import Path
from typing import Any

from saltfish.browser import _resolve_chrome_executable, check_page_gate, has_login_cookies
from saltfish.config import BrowserConfig


class _MockCDP:
    def __init__(
        self,
        *,
        url: str = "",
        body: str = "",
        cookies: list[dict] | None = None,
        dom_signals: dict | None = None,
    ) -> None:
        self._url = url
        self._body = body
        self._cookies = cookies or []
        self._dom_signals = dom_signals or {}

    def get_url(self) -> str:
        return self._url

    def get_body_text(self) -> str:
        return self._body

    def get_cookies(self, urls=None) -> list[dict]:
        return self._cookies

    def get_gate_dom_signals(self) -> dict[str, bool]:
        return self._dom_signals


def test_check_page_gate_verification_and_login() -> None:
    assert check_page_gate(_MockCDP(url="https://sec.taobao.com/punish")) == "verification_required"
    assert check_page_gate(_MockCDP(url="https://www.goofish.com", dom_signals={"baxia": True})) == "verification_required"
    assert check_page_gate(_MockCDP(url="https://www.goofish.com", dom_signals={"mini_login": True})) == "login_required"
    assert check_page_gate(_MockCDP(url="https://login.taobao.com/member/login.jhtml")) == "login_required"
    assert check_page_gate(_MockCDP(url="https://www.goofish.com/search?q=a6400", body="请先登录")) == "login_required"
    assert check_page_gate(_MockCDP(url="https://www.goofish.com/search?q=a6400", body="闲鱼商品列表" * 200)) is None


def test_has_login_cookies() -> None:
    assert has_login_cookies(_MockCDP(cookies=[{"name": "cna", "value": "xyz"}])) is False
    assert has_login_cookies(_MockCDP(cookies=[{"name": "cookie2", "value": "abc"}])) is True
    assert has_login_cookies(_MockCDP(cookies=[{"name": "_tb_token_", "value": ""}])) is False


def test_resolve_chrome_executable_env_override(tmp_path: Path, monkeypatch: Any) -> None:
    fake_bin = tmp_path / "chromium"
    fake_bin.write_text("", encoding="utf-8")
    monkeypatch.setenv("SALTFISH_CHROME_BIN", str(fake_bin))
    resolved = _resolve_chrome_executable(BrowserConfig())
    assert Path(resolved) == fake_bin
