"""Local Chrome session management via native Chrome DevTools Protocol (CDP)."""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from websockets.sync.client import connect

from saltfish.config import BrowserConfig

_DEFAULT_CHROME_PATHS = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path("/usr/bin/chromium"),
    Path("/usr/bin/chromium-browser"),
    Path("/usr/bin/google-chrome"),
    Path("/usr/bin/google-chrome-stable"),
)

_VERIFICATION_URL_HINTS = ("punish", "baxia", "sec.taobao", "nocaptcha", "verify")
_VERIFICATION_TEXT_HINTS = ("请完成验证", "拖动滑块", "滑动验证", "安全验证", "人机验证")

_LOGIN_URL_HINTS = ("login.taobao.com", "passport.goofish.com", "login.m.taobao.com", "mini_login")
_LOGIN_TEXT_HINTS = ("扫码登录", "密码登录", "请先登录", "登录后查看")

_LOGIN_COOKIE_NAMES = {"cookie2", "unb", "sgcookie", "_tb_token_", "havana_lgc_exp"}


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _is_container_or_headless() -> bool:
    if Path("/.dockerenv").exists():
        return True
    if os.environ.get("SALTFISH_HEADLESS", "").strip().lower() in ("1", "true", "yes"):
        return True
    if sys.platform != "win32" and not os.environ.get("DISPLAY"):
        return True
    return False


def _resolve_chrome_executable(config: BrowserConfig) -> str:
    if config.executable_path:
        exe = Path(config.executable_path)
        if exe.exists():
            return str(exe)
        raise FileNotFoundError(f"Configured Chrome executable not found: {config.executable_path}")

    env_bin = str(os.environ.get("SALTFISH_CHROME_BIN") or "").strip()
    if env_bin:
        env_path = Path(env_bin)
        if env_path.exists():
            return str(env_path)

    for candidate in _DEFAULT_CHROME_PATHS:
        if candidate.exists():
            return str(candidate)

    for cmd_name in ("chrome", "google-chrome", "chromium", "chromium-browser"):
        which_chrome = shutil.which(cmd_name)
        if which_chrome:
            return which_chrome

    raise FileNotFoundError("Google Chrome / Chromium executable not found on this machine.")


class CDPClient:
    """Minimal synchronous CDP client over websockets."""

    def __init__(self, ws: Any) -> None:
        self._ws = ws
        self._next_id = 1
        self._capture_substrings: tuple[str, ...] = ()
        self._matched_requests: dict[str, str] = {}
        self._finished_ids: list[str] = []

    def _handle_event(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Network.responseReceived":
            req_id = str(params.get("requestId") or "")
            url = str((params.get("response") or {}).get("url") or "")
            if req_id and self._capture_substrings and any(sub in url for sub in self._capture_substrings):
                self._matched_requests[req_id] = url
        elif method == "Network.loadingFinished":
            req_id = str(params.get("requestId") or "")
            if req_id and req_id in self._matched_requests and req_id not in self._finished_ids:
                self._finished_ids.append(req_id)

    def send(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        """Send a CDP command and wait for its matching response."""
        cmd_id = self._next_id
        self._next_id += 1
        payload: dict[str, Any] = {"id": cmd_id, "method": method}
        if params is not None:
            payload["params"] = params

        self._ws.send(json.dumps(payload))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"CDP command timed out: {method}")
            raw = self._ws.recv(timeout=remaining)
            msg = json.loads(raw)
            if msg.get("id") == cmd_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error in {method}: {msg['error']}")
                return msg.get("result") or {}
            self._handle_event(msg)

    def drain_events(self, duration_sec: float) -> None:
        """Process incoming CDP events for duration_sec seconds."""
        deadline = time.monotonic() + max(0.0, duration_sec)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                raw = self._ws.recv(timeout=min(0.2, remaining))
            except TimeoutError:
                continue
            msg = json.loads(raw)
            if "id" not in msg:
                self._handle_event(msg)

    def enable_domains(self) -> None:
        """Enable Page, Network, and Runtime domains."""
        self.send("Page.enable")
        self.send("Network.enable")
        self.send("Runtime.enable")

    def set_cookies(self, cookies: list[dict[str, Any]]) -> int:
        """Inject normalized cookies into the browser context via Network.setCookies."""
        if not cookies:
            return 0
        self.send("Network.setCookies", {"cookies": cookies})
        return len(cookies)

    def start_capture(self, url_substrings: tuple[str, ...]) -> None:
        """Start recording response bodies whose URLs match any substring."""
        self._capture_substrings = url_substrings
        self._matched_requests.clear()
        self._finished_ids.clear()

    def collect_captured_json(self) -> list[dict[str, Any]]:
        """Fetch and decode JSON payloads for matched network requests."""
        ordered_ids = list(self._finished_ids)
        for req_id in self._matched_requests:
            if req_id not in ordered_ids:
                ordered_ids.append(req_id)

        collected: list[dict[str, Any]] = []
        for req_id in ordered_ids:
            try:
                res = self.send("Network.getResponseBody", {"requestId": req_id})
            except Exception:
                continue
            body = res.get("body") or ""
            if res.get("base64Encoded"):
                try:
                    body = base64.b64decode(body).decode("utf-8", errors="replace")
                except Exception:
                    continue
            try:
                parsed = json.loads(body)
            except Exception:
                continue
            if isinstance(parsed, dict):
                collected.append(parsed)
        return collected

    def navigate(self, url: str, wait_sec: float = 3.0) -> None:
        """Navigate to URL and drain network/page events."""
        self.send("Page.navigate", {"url": url})
        self.drain_events(wait_sec)

    def evaluate(self, expression: str) -> Any:
        """Evaluate JavaScript expression in page context and return its value."""
        res = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
        )
        return (res.get("result") or {}).get("value")

    def get_url(self) -> str:
        """Return current page URL."""
        return str(self.evaluate("window.location.href") or "")

    def get_body_text(self) -> str:
        """Return visible body text."""
        return str(self.evaluate("document.body ? document.body.innerText : ''") or "")

    def get_gate_dom_signals(self) -> dict[str, bool]:
        """Inspect DOM for known risk-control dialogs or mini_login iframe overlays."""
        res = self.evaluate(
            """(() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const s = window.getComputedStyle(el);
                    return s.display !== 'none' && s.visibility !== 'hidden' && (el.offsetWidth > 0 || el.offsetHeight > 0);
                };
                const baxia = isVisible(document.querySelector('div.baxia-dialog-mask'));
                const middleware = isVisible(document.querySelector('div.J_MIDDLEWARE_FRAME_WIDGET'));
                const miniLogin = isVisible(document.querySelector('iframe[src*="mini_login"], iframe[src*="passport.goofish.com"]'));
                return { baxia, middleware, mini_login: miniLogin };
            })()"""
        )
        return dict(res or {})

    def get_cookies(self, urls: list[str] | None = None) -> list[dict[str, Any]]:
        """Return browser cookies via Network.getCookies."""
        params = {"urls": urls} if urls else {}
        res = self.send("Network.getCookies", params)
        return list(res.get("cookies") or [])


def _wait_for_cdp_ws_url(port: int, timeout_sec: float = 15.0) -> str:
    deadline = time.monotonic() + timeout_sec
    endpoint = f"http://127.0.0.1:{port}/json/list"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        try:
            with opener.open(endpoint, timeout=2.0) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
            for target in targets:
                if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                    return str(target["webSocketDebuggerUrl"])
        except Exception:
            pass
        time.sleep(0.25)
    raise TimeoutError(f"Chrome remote debugging endpoint did not become ready on port {port}.")


@contextmanager
def open_chrome_cdp(
    config: BrowserConfig,
    *,
    for_login: bool = False,
    cookies: list[dict[str, Any]] | None = None,
    ephemeral_profile: bool = False,
) -> Iterator[CDPClient]:
    """Launch real local Chrome (persistent or isolated ephemeral profile) and connect via CDP."""
    temp_dir_obj: tempfile.TemporaryDirectory[str] | None = None
    if ephemeral_profile:
        temp_dir_obj = tempfile.TemporaryDirectory(prefix="saltfish_chrome_")
        user_data_dir = Path(temp_dir_obj.name)
    else:
        config.profile_dir.mkdir(parents=True, exist_ok=True)
        user_data_dir = config.profile_dir

    chrome_exe = _resolve_chrome_executable(config)
    port = _find_free_port()

    cmd = [
        chrome_exe,
        f"--user-data-dir={user_data_dir}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
        f"--window-size={config.viewport_width},{config.viewport_height}",
    ]
    if not for_login and _is_container_or_headless():
        cmd.extend(
            [
                "--headless=new",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
            ]
        )
    elif not for_login and config.start_minimized:
        cmd.append("--start-minimized")
    if config.no_proxy:
        cmd.append("--no-proxy-server")
    cmd.append("about:blank")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ws = None
    try:
        ws_url = _wait_for_cdp_ws_url(port, timeout_sec=15.0)
        ws = connect(ws_url, max_size=32 * 1024 * 1024)
        client = CDPClient(ws)
        client.enable_domains()
        if cookies:
            client.set_cookies(cookies)
        yield client
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if temp_dir_obj is not None:
            try:
                temp_dir_obj.cleanup()
            except Exception:
                pass


def check_page_gate(cdp: CDPClient) -> str | None:
    """Detect verification/CAPTCHA or login wall on the active page."""
    url_lower = cdp.get_url().lower()
    if any(hint in url_lower for hint in _VERIFICATION_URL_HINTS):
        return "verification_required"
    if any(hint in url_lower for hint in _LOGIN_URL_HINTS):
        return "login_required"

    try:
        dom_signals = cdp.get_gate_dom_signals()
    except Exception:
        dom_signals = {}
    if dom_signals.get("baxia") or dom_signals.get("middleware"):
        return "verification_required"
    if dom_signals.get("mini_login"):
        return "login_required"

    try:
        body_text = cdp.get_body_text()
    except Exception:
        body_text = ""

    if any(hint in body_text for hint in _VERIFICATION_TEXT_HINTS):
        return "verification_required"

    if len(body_text.strip()) < 600 and any(hint in body_text for hint in _LOGIN_TEXT_HINTS):
        return "login_required"
    return None


def has_login_cookies(cdp: CDPClient) -> bool:
    """Check whether Goofish/Taobao session cookies exist in the browser context."""
    cookies = cdp.get_cookies(["https://www.goofish.com"])
    names = {c.get("name", "") for c in cookies if c.get("value")}
    return bool(names & _LOGIN_COOKIE_NAMES)


def check_login_state(cdp: CDPClient) -> tuple[bool, str | None]:
    """Navigate to goofish.com homepage and inspect real server login acceptance and gate state."""
    cdp.start_capture(("idlemessage.pc.loginuser.get",))
    cdp.navigate("https://www.goofish.com", wait_sec=3.0)
    gate = check_page_gate(cdp)
    if gate is not None:
        return False, gate

    payloads = cdp.collect_captured_json()
    for p in payloads:
        ret_joined = " ".join(str(x) for x in (p.get("ret") or []))
        data = p.get("data") or {}
        if "SUCCESS" in ret_joined and (data.get("userId") or data.get("nick")):
            return True, None
        if "FAIL_SYS_SESSION_EXPIRED" in ret_joined:
            return False, "login_required"

    return has_login_cookies(cdp), None
