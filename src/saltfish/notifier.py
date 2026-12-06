"""Windows Toast, Enterprise WeChat Bot notifications, and Markdown alert archive."""

from __future__ import annotations

import base64
import html
import json
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

_POWERSHELL_AUMID = (
    r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
)
_ITEM_ID_RE = re.compile(r"item\?id=(\d+)")
_WECOM_MAX_BYTES = 4000


def is_valid_http_url(url: str) -> bool:
    """Allow only http/https URLs in notification links and webhooks."""
    if not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def clean_desktop_link(url: str) -> str:
    """Shorten noisy search-tracking parameters on Goofish item URLs."""
    cleaned = (url or "").strip()
    match = _ITEM_ID_RE.search(cleaned)
    if match:
        return f"https://www.goofish.com/item?id={match.group(1)}"
    return cleaned


def convert_goofish_link(url: str) -> str:
    """Convert Goofish PC item link to mobile App sharexy link (aligned with ai-goofish-monitor)."""
    cleaned = (url or "").strip()
    match = _ITEM_ID_RE.search(cleaned)
    if match:
        item_id = match.group(1)
        bfp_json = f'{{"id":{item_id}}}'
        return (
            "https://pages.goofish.com/sharexy"
            f"?loadingVisible=false&bft=item&bfs=idlepc.item&spm=a21ybx.item.0.0&bfp={quote(bfp_json)}"
        )
    return cleaned


def _truncate_utf8(text: str, max_bytes: int = _WECOM_MAX_BYTES) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix = "\n...(内容已截断)"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    return encoded[:budget].decode("utf-8", errors="ignore") + suffix


def _clip_text(text: str, max_chars: int) -> str:
    """Normalize whitespace and clip long strings cleanly with an ellipsis."""
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if max_chars <= 0 or len(cleaned) <= max_chars:
        return cleaned
    if max_chars == 1:
        return "…"
    return cleaned[: max_chars - 1].rstrip() + "…"


def build_toast_xml(title: str, message: str, url: str = "") -> str:
    """Build XML payload for WinRT ToastNotification."""
    safe_title = html.escape(title or "Saltfish 闲鱼提醒", quote=True)
    safe_msg = html.escape(message or "", quote=True)

    valid_url = url.strip() if is_valid_http_url(url) else ""
    if valid_url:
        safe_url = html.escape(valid_url, quote=True)
        toast_attrs = f' activationType="protocol" launch="{safe_url}"'
        actions_xml = (
            "<actions>"
            f'<action content="打开闲鱼" arguments="{safe_url}" activationType="protocol"/>'
            "</actions>"
        )
    else:
        toast_attrs = ""
        actions_xml = ""

    return (
        f"<toast{toast_attrs}>"
        "<visual>"
        '<binding template="ToastGeneric">'
        f"<text>{safe_title}</text>"
        f"<text>{safe_msg}</text>"
        "</binding>"
        "</visual>"
        f"{actions_xml}"
        "</toast>"
    )


def send_windows_toast(
    title: str,
    message: str,
    url: str = "",
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Dispatch a native Windows Toast notification via PowerShell WinRT."""
    xml_payload = build_toast_xml(title, message, url)
    if dry_run:
        return {
            "ok": True,
            "channel": "windows_toast",
            "dry_run": True,
            "xml": xml_payload,
            "error": "",
        }

    xml_b64 = base64.b64encode(xml_payload.encode("utf-8")).decode("ascii")
    ps_script = f"""
$ErrorActionPreference = 'Stop'
$xmlText = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{xml_b64}'))
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xmlDoc = New-Object Windows.Data.Xml.Dom.XmlDocument
$xmlDoc.LoadXml($xmlText)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xmlDoc)
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_POWERSHELL_AUMID}')
$notifier.Show($toast)
""".strip()

    encoded_cmd = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded_cmd],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "channel": "windows_toast",
            "dry_run": False,
            "error": (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip(),
        }

    return {
        "ok": True,
        "channel": "windows_toast",
        "dry_run": False,
        "error": "",
    }


def build_wecom_markdown(
    title: str,
    message: str,
    url: str = "",
    *,
    score: int | None = None,
    alert: bool = False,
    pcurl_to_mobile: bool = True,
    inquiry_script: str = "",
    bargain_script: str = "",
    scripts_mode: str = "inline",
) -> dict[str, Any]:
    """Build compact Enterprise WeChat group bot markdown payload."""
    if alert:
        lines = [
            f"## ⚠️ Saltfish 监控告警：{title}",
            "",
            f"- **详情**：{message}",
        ]
        if is_valid_http_url(url):
            desktop_link = clean_desktop_link(url)
            mobile_link = convert_goofish_link(desktop_link) if pcurl_to_mobile else ""
            if mobile_link and mobile_link != desktop_link:
                lines.append(
                    f"- **手机端直达**：[打开闲鱼 App]({mobile_link})（企微内点右上角 `···` → 在浏览器中打开可跳转）"
                )
            lines.append(f"- **电脑端链接**：[查看商品详情]({desktop_link})")
    else:
        reason_text = _clip_text(message, 160)
        score_suffix = f"（**{score}/10**）" if score is not None else ""
        lines = [
            f"## 🚨 闲鱼好物推荐：{title}",
            "",
            f"- **推荐理由**：{reason_text}{score_suffix}",
        ]
        if is_valid_http_url(url):
            desktop_link = clean_desktop_link(url)
            mobile_link = convert_goofish_link(desktop_link) if pcurl_to_mobile else ""
            if mobile_link and mobile_link != desktop_link:
                lines.append(
                    f"- **手机端直达**：[打开闲鱼 App]({mobile_link})（点 `···` → 浏览器打开） | **电脑端链接**：[查看详情]({desktop_link})"
                )
            else:
                lines.append(f"- **电脑端链接**：[查看详情]({desktop_link})")

        inq = (inquiry_script or "").strip()
        bar = (bargain_script or "").strip()
        mode = (scripts_mode or "inline").strip().lower()
        if inq or bar:
            if mode == "inline":
                if inq:
                    lines.append(f"> **询问话术**：{_clip_text(inq, 90)}")
                if bar:
                    lines.append(f"> **砍价话术**：{_clip_text(bar, 80)}")
            elif mode == "log_only":
                lines.append("> 💬 已生成询问/砍价话术（按需查看本地 recommended.md 折叠区）")

    content = _truncate_utf8("\n".join(lines))
    return {
        "msgtype": "markdown",
        "markdown": {"content": content},
    }


def build_wecom_scripts_text(
    title: str,
    inquiry_script: str = "",
    bargain_script: str = "",
) -> dict[str, Any]:
    """Build a compact follow-up plain-text message for copy-ready inquiry & bargain scripts."""
    lines = [f"💬 沟通话术｜{_clip_text(title, 36)}"]
    inq = (inquiry_script or "").strip()
    bar = (bargain_script or "").strip()
    if inq:
        lines.append(f"【询问】{_clip_text(inq, 110)}")
    if bar:
        lines.append(f"【砍价】{_clip_text(bar, 100)}")
    return {
        "msgtype": "text",
        "text": {"content": "\n".join(lines)},
    }


def _post_wecom_payload(
    bot_url: str,
    payload: dict[str, Any],
    *,
    no_proxy: bool = True,
    opener: Any = None,
) -> dict[str, Any]:
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        bot_url.strip(),
        data=body_bytes,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    http_opener = opener or (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if no_proxy
        else urllib.request.build_opener()
    )

    try:
        with http_opener.open(req, timeout=10) as resp:
            raw_resp = resp.read().decode("utf-8", errors="replace")
            status_code = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "channel": "wecom",
            "dry_run": False,
            "error": f"HTTP {exc.code}: {exc.reason}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "channel": "wecom",
            "dry_run": False,
            "error": str(exc),
        }

    if status_code >= 400:
        return {
            "ok": False,
            "channel": "wecom",
            "dry_run": False,
            "error": f"HTTP {status_code}: {raw_resp[:200]}",
        }

    try:
        parsed = json.loads(raw_resp)
    except Exception:
        parsed = {}

    errcode = parsed.get("errcode", 0)
    if errcode != 0:
        return {
            "ok": False,
            "channel": "wecom",
            "dry_run": False,
            "error": f"WeCom errcode {errcode}: {parsed.get('errmsg', 'unknown error')}",
        }

    return {
        "ok": True,
        "channel": "wecom",
        "dry_run": False,
        "error": "",
    }


def send_wecom_bot(
    bot_url: str,
    title: str,
    message: str,
    url: str = "",
    *,
    score: int | None = None,
    alert: bool = False,
    pcurl_to_mobile: bool = True,
    no_proxy: bool = True,
    inquiry_script: str = "",
    bargain_script: str = "",
    scripts_mode: str = "inline",
    dry_run: bool = False,
    opener: Any = None,
) -> dict[str, Any]:
    """Send markdown notification (and optional split scripts) to Enterprise WeChat bot webhook."""
    if not is_valid_http_url(bot_url):
        return {
            "ok": False,
            "channel": "wecom",
            "dry_run": dry_run,
            "error": "Invalid WeCom webhook URL (expected https://qyapi.weixin.qq.com/...)",
        }

    mode = (scripts_mode or "inline").strip().lower()
    has_scripts = not alert and bool((inquiry_script or "").strip() or (bargain_script or "").strip())
    payload = build_wecom_markdown(
        title,
        message,
        url,
        score=score,
        alert=alert,
        pcurl_to_mobile=pcurl_to_mobile,
        inquiry_script=inquiry_script,
        bargain_script=bargain_script,
        scripts_mode=mode,
    )
    scripts_payload = (
        build_wecom_scripts_text(title, inquiry_script, bargain_script)
        if (has_scripts and mode == "split")
        else None
    )
    if dry_run:
        out: dict[str, Any] = {
            "ok": True,
            "channel": "wecom",
            "dry_run": True,
            "payload": payload,
            "error": "",
        }
        if scripts_payload is not None:
            out["scripts_payload"] = scripts_payload
        return out

    main_res = _post_wecom_payload(bot_url, payload, no_proxy=no_proxy, opener=opener)
    if not main_res.get("ok") or scripts_payload is None:
        return main_res

    split_res = _post_wecom_payload(bot_url, scripts_payload, no_proxy=no_proxy, opener=opener)
    if not split_res.get("ok"):
        return {
            "ok": False,
            "channel": "wecom",
            "dry_run": False,
            "error": f"Main card sent, split scripts failed: {split_res.get('error', '')}",
        }
    return main_res


def dispatch_notifications(
    *,
    title: str,
    message: str,
    url: str = "",
    score: int | None = None,
    alert: bool = False,
    windows_toast_enabled: bool = True,
    wecom_bot_url: str = "",
    pcurl_to_mobile: bool = True,
    no_proxy: bool = True,
    inquiry_script: str = "",
    bargain_script: str = "",
    scripts_mode: str = "inline",
    channel: str = "all",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Dispatch notifications to configured channels (Windows Toast and/or WeCom Bot)."""
    results: list[dict[str, Any]] = []
    target_toast = channel in ("all", "toast") and windows_toast_enabled
    target_wecom = channel in ("all", "wecom") and (bool(wecom_bot_url) or channel == "wecom")

    if target_toast:
        results.append(send_windows_toast(title, message, url=url, dry_run=dry_run))
    if target_wecom:
        results.append(
            send_wecom_bot(
                wecom_bot_url,
                title,
                message,
                url=url,
                score=score,
                alert=alert,
                pcurl_to_mobile=pcurl_to_mobile,
                no_proxy=no_proxy,
                inquiry_script=inquiry_script,
                bargain_script=bargain_script,
                scripts_mode=scripts_mode,
                dry_run=dry_run,
            )
        )

    if not results:
        return {
            "ok": True,
            "dry_run": dry_run,
            "channels": [{"ok": True, "channel": "disabled", "dry_run": dry_run, "error": ""}],
        }

    return {
        "ok": any(r.get("ok") for r in results),
        "dry_run": dry_run,
        "channels": results,
    }


def append_alert_log(
    log_path: Path,
    *,
    item_id: str,
    title: str,
    message: str,
    url: str,
    score: int | None = None,
    inquiry_script: str = "",
    bargain_script: str = "",
) -> None:
    """Append an approved item recommendation (with optional collapsible scripts) to the local log."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.exists():
        log_path.write_text("# Saltfish 推荐好物记录\n\n", encoding="utf-8")

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    score_str = f" | 评分: {score}/10" if score is not None else ""
    parts = [
        f"## [{ts}] {title}\n",
        f"- **Item ID**: `{item_id}`{score_str}\n",
        f"- **推荐理由**: {message}\n",
        f"- **链接**: {url}\n",
    ]
    inq = (inquiry_script or "").strip()
    bar = (bargain_script or "").strip()
    if inq or bar:
        parts.append("\n<details>\n<summary>💬 展开询问与砍价话术</summary>\n\n")
        if inq:
            parts.append(f"- **询问话术**：{inq}\n")
        if bar:
            parts.append(f"- **砍价话术**：{bar}\n")
        parts.append("\n</details>\n")
    parts.append("\n")

    with log_path.open("a", encoding="utf-8") as fh:
        fh.write("".join(parts))
