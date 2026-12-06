"""Tests for Windows Toast, WeCom Bot notifications, and alert log archiving."""

import json
from pathlib import Path

from saltfish.notifier import (
    append_alert_log,
    build_toast_xml,
    build_wecom_markdown,
    build_wecom_scripts_text,
    clean_desktop_link,
    convert_goofish_link,
    dispatch_notifications,
    send_wecom_bot,
    send_windows_toast,
)


class _FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeOpener:
    def __init__(self, response_payload: dict, status: int = 200) -> None:
        self._payload = response_payload
        self._status = status
        self.requests = []

    def open(self, req, timeout: int = 10):
        self.requests.append((req, timeout))
        return _FakeHTTPResponse(self._payload, status=self._status)


def test_build_toast_xml_escapes_special_chars_and_validates_url() -> None:
    xml_ok = build_toast_xml(
        '3200元 "索尼" <A6400>',
        "成色95新 & 箱说全",
        url="https://www.goofish.com/item?id=123&spm=abc",
    )
    assert "&lt;A6400&gt;" in xml_ok
    assert "&amp;" in xml_ok
    assert "&quot;" in xml_ok
    assert 'activationType="protocol"' in xml_ok
    assert "https://www.goofish.com/item?id=123&amp;spm=abc" in xml_ok

    xml_bad_url = build_toast_xml("提醒", "测试", url="javascript:alert(1)")
    assert 'activationType="protocol"' not in xml_bad_url


def test_send_windows_toast_dry_run() -> None:
    res = send_windows_toast("测试标题", "测试内容", url="https://www.goofish.com/item?id=1", dry_run=True)
    assert res["ok"] is True
    assert res["dry_run"] is True
    assert "<toast" in res["xml"]


def test_link_conversion_and_wecom_markdown() -> None:
    raw = "https://www.goofish.com/item?id=987654321&referPage=Page_xySearchResult"
    assert clean_desktop_link(raw) == "https://www.goofish.com/item?id=987654321"
    mobile = convert_goofish_link(raw)
    assert mobile.startswith("https://pages.goofish.com/sharexy?")
    assert "987654321" in mobile

    deal_md = build_wecom_markdown("520元 SE3 128G", "个人一手全原", url=raw, score=9)
    text = deal_md["markdown"]["content"]
    assert "闲鱼好物推荐" in text
    assert "手机端直达" in text
    assert "电脑端链接" in text
    assert "9/10" in text

    long_md = build_wecom_markdown("标题", "测试内容" * 1000, alert=True)
    assert len(long_md["markdown"]["content"].encode("utf-8")) <= 4000


def test_wecom_scripts_modes_and_clipping() -> None:
    url = "https://www.goofish.com/item?id=123456"
    long_inq = "请问" + "A" * 120
    long_bar = "砍价" + "B" * 120

    inline_md = build_wecom_markdown(
        "¥382 SE2 64G 美版",
        "美版电池99%，成色佳" * 20,
        url=url,
        score=8,
        inquiry_script=long_inq,
        bargain_script=long_bar,
        scripts_mode="inline",
    )["markdown"]["content"]
    assert "> **询问话术**：请问" in inline_md
    assert "> **砍价话术**：砍价" in inline_md
    assert inline_md.count("…") >= 3  # clipped reason + clipped scripts

    log_only_md = build_wecom_markdown(
        "¥382 SE2 64G 美版",
        "个人闲置",
        url=url,
        score=8,
        inquiry_script="请问是否无锁？",
        scripts_mode="log_only",
    )["markdown"]["content"]
    assert "recommended.md" in log_only_md
    assert "询问话术" not in log_only_md

    split_md = build_wecom_markdown(
        "¥382 SE2 64G 美版",
        "个人闲置",
        url=url,
        score=8,
        inquiry_script="请问是否无锁？",
        bargain_script="350包顺丰出吗？",
        scripts_mode="split",
    )["markdown"]["content"]
    assert "询问话术" not in split_md
    assert "砍价话术" not in split_md

    no_script_md = build_wecom_markdown(
        "¥382 SE2 64G 美版",
        "个人闲置",
        url=url,
        score=8,
        scripts_mode="inline",
    )["markdown"]["content"]
    assert "询问话术" not in no_script_md
    assert "recommended.md" not in no_script_md

    split_text = build_wecom_scripts_text(
        "¥382 SE2 64G 美版",
        inquiry_script="请问是否无锁？",
        bargain_script="350包顺丰出吗？",
    )
    assert split_text["msgtype"] == "text"
    assert "【询问】请问是否无锁？" in split_text["text"]["content"]
    assert "【砍价】350包顺丰出吗？" in split_text["text"]["content"]


def test_send_wecom_bot_and_dispatch() -> None:
    bad = send_wecom_bot("not-a-url", "t", "m")
    assert bad["ok"] is False

    dry = send_wecom_bot("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc", "t", "m", dry_run=True)
    assert dry["ok"] is True
    assert dry["dry_run"] is True

    ok_opener = _FakeOpener({"errcode": 0, "errmsg": "ok"})
    ok_res = send_wecom_bot(
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc",
        "t",
        "m",
        opener=ok_opener,
    )
    assert ok_res["ok"] is True
    assert len(ok_opener.requests) == 1

    split_opener = _FakeOpener({"errcode": 0, "errmsg": "ok"})
    split_res = send_wecom_bot(
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc",
        "¥382 SE2",
        "个人闲置",
        inquiry_script="请问官方无锁吗？",
        bargain_script="350可以吗？",
        scripts_mode="split",
        opener=split_opener,
    )
    assert split_res["ok"] is True
    assert len(split_opener.requests) == 2

    err_opener = _FakeOpener({"errcode": 93000, "errmsg": "invalid webhook"})
    err_res = send_wecom_bot(
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc",
        "t",
        "m",
        opener=err_opener,
    )
    assert err_res["ok"] is False
    assert "93000" in err_res["error"]

    multi = dispatch_notifications(
        title="500元 SE3",
        message="全原个人机",
        url="https://www.goofish.com/item?id=123",
        score=8,
        windows_toast_enabled=True,
        wecom_bot_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc",
        dry_run=True,
    )
    assert multi["ok"] is True
    assert [c["channel"] for c in multi["channels"]] == ["windows_toast", "wecom"]


def test_append_alert_log(tmp_path: Path) -> None:
    log_path = tmp_path / "recommended.md"
    append_alert_log(
        log_path,
        item_id="12345",
        title="3200元 索尼 A6400",
        message="个人一手箱说全",
        url="https://www.goofish.com/item?id=12345",
        score=9,
    )
    content = log_path.read_text(encoding="utf-8")
    assert "Saltfish 推荐好物记录" in content
    assert "12345" in content
    assert "评分: 9/10" in content
    assert "<details>" not in content

    append_alert_log(
        log_path,
        item_id="67890",
        title="¥382 SE2",
        message="美版个人机",
        url="https://www.goofish.com/item?id=67890",
        score=8,
        inquiry_script="请问是否无锁且可还原？",
        bargain_script="350包顺丰能出吗？",
    )
    content2 = log_path.read_text(encoding="utf-8")
    assert "<details>" in content2
    assert "💬 展开询问与砍价话术" in content2
    assert "请问是否无锁且可还原？" in content2
    assert "350包顺丰能出吗？" in content2
