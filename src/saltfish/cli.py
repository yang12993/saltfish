"""Command-line interface for Saltfish."""

from __future__ import annotations

import argparse
from datetime import datetime
import getpass
import json
import re
import socket
import sys
from pathlib import Path
from typing import Any

from saltfish.accounts import (
    has_auth_cookie,
    import_cookie_header,
    import_state_file,
    list_account_files,
    load_cookies_from_state_file,
    resolve_session_plan,
)
from saltfish.browser import check_login_state, has_login_cookies, open_chrome_cdp
from saltfish.config import (
    AppConfig,
    clear_wecom_bot_url,
    load_config,
    load_watchlist,
    load_wecom_bot_url,
    mask_webhook_url,
    save_wecom_bot_url,
)
from saltfish.db import Database
from saltfish.notifier import (
    append_alert_log,
    dispatch_notifications,
    is_valid_http_url,
    send_wecom_bot,
)
from saltfish.scraper import check_items_availability, run_scan

_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
_ITEM_URL_ID_RE = re.compile(r"item\?id=(\d+)")


def _resolve_notif_item_id(item_id: str, url: str) -> str:
    cleaned = (item_id or "").strip()
    if cleaned:
        return cleaned
    match = _ITEM_URL_ID_RE.search(url or "")
    return match.group(1) if match else ""


def _resolve_effective_score(
    explicit_score: int | None,
    item_id: str,
    db: Database,
    marks_score_map: dict[str, int] | None = None,
) -> int | None:
    if explicit_score is not None:
        return int(explicit_score)
    if item_id and marks_score_map and item_id in marks_score_map:
        return int(marks_score_map[item_id])
    if item_id:
        row = db.get_item(item_id)
        if row and row.get("agent_score") is not None:
            return int(row["agent_score"])
    return None


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def _load_runtime(root_dir: Path) -> tuple[AppConfig, Database]:
    app_config = load_config(root_dir / "config.yaml", root_dir=root_dir)
    db = Database(app_config.storage.db_path)
    return app_config, db


def _cmd_login(root_dir: Path) -> int:
    app_config, db = _load_runtime(root_dir)
    print("正在打开本地 Chrome 并访问闲鱼 (https://www.goofish.com)...")
    print("请在浏览器窗口中手动扫码或登录闲鱼账号（建议使用小号）。")
    with open_chrome_cdp(app_config.browser, for_login=True) as cdp:
        cdp.navigate("https://www.goofish.com", wait_sec=2.0)
        input("登录完成后，请回到此终端按 Enter 键保存会话并退出...")
        logged_in = has_login_cookies(cdp)
        if logged_in:
            db.clear_guard_state()
        print(json.dumps({"logged_in": logged_in, "profile_dir": str(app_config.browser.profile_dir)}, ensure_ascii=False))
    return 0


def _cmd_check_login(root_dir: Path) -> int:
    app_config, _ = _load_runtime(root_dir)
    plan = resolve_session_plan(None, app_config)
    cookies = load_cookies_from_state_file(plan.state_files[0]) if (plan.mode == "account_state" and plan.state_files) else None
    ephemeral = plan.mode != "profile"
    with open_chrome_cdp(
        app_config.browser,
        for_login=False,
        cookies=cookies,
        ephemeral_profile=ephemeral,
    ) as cdp:
        logged_in, gate = check_login_state(cdp)
        print(
            json.dumps(
                {
                    "logged_in": logged_in,
                    "gate": gate,
                    "session_mode": plan.mode,
                    "account": plan.state_files[0].stem if plan.state_files else None,
                },
                ensure_ascii=False,
            )
        )
    return 0


def _cmd_scan(root_dir: Path, task_id: str | None, dry_run: bool, guest: bool) -> int:
    app_config, db = _load_runtime(root_dir)
    tasks = load_watchlist(root_dir / "watchlist.yaml")
    if task_id:
        tasks = [t for t in tasks if t.id == task_id]
        if not tasks:
            print(json.dumps({"status": "error", "error": f"Unknown task id: {task_id}"}, ensure_ascii=False))
            return 1

    summary = run_scan(app_config, tasks, db, dry_run=dry_run, force_guest=guest)
    compact = {k: v for k, v in summary.items() if k != "candidates"}
    print(json.dumps(compact, ensure_ascii=False, indent=2))
    return 0


def _cmd_mark(
    root_dir: Path,
    item_id: str,
    decision: str,
    reason: str,
    score: int | None,
    task_id: str | None,
) -> int:
    _, db = _load_runtime(root_dir)
    updated = db.mark_decision(item_id, decision, reason, score=score, task_id=task_id)
    print(
        json.dumps(
            {"ok": updated > 0, "updated": updated, "item_id": item_id, "decision": decision},
            ensure_ascii=False,
        )
    )
    return 0 if updated > 0 else 1


def _cmd_notify(
    root_dir: Path,
    title: str,
    message: str,
    url: str,
    item_id: str,
    score: int | None,
    alert: bool,
    channel: str,
    dry_run: bool,
    inquiry_script: str = "",
    bargain_script: str = "",
) -> int:
    app_config, db = _load_runtime(root_dir)
    resolved_item_id = _resolve_notif_item_id(item_id, url)
    min_score = int(app_config.notification.min_notify_score)
    eff_score = _resolve_effective_score(score, resolved_item_id, db) if not alert else score
    if not alert and min_score > 0 and eff_score is not None and eff_score < min_score:
        if not dry_run and resolved_item_id and (inquiry_script.strip() or bargain_script.strip()):
            db.save_item_scripts(
                resolved_item_id,
                inquiry_script=inquiry_script,
                bargain_script=bargain_script,
            )
        print(
            json.dumps(
                {
                    "ok": True,
                    "skipped_low_score": True,
                    "item_id": resolved_item_id,
                    "score": eff_score,
                    "min_notify_score": min_score,
                },
                ensure_ascii=False,
            )
        )
        return 0
    if not dry_run and not alert and resolved_item_id:
        row = db.get_item(resolved_item_id)
        if row and (row.get("followup_status") == "expired" or (row.get("detail") or {}).get("is_available") is False):
            reason = (row.get("detail") or {}).get("unavailable_reason") or row.get("filter_reason") or "already_expired"
            db.mark_unavailable(resolved_item_id, reason)
            print(
                json.dumps(
                    {"ok": True, "skipped_unavailable": True, "item_id": resolved_item_id, "reason": reason},
                    ensure_ascii=False,
                )
            )
            return 0
        if app_config.notification.verify_available_before_notify:
            target_url = url or f"https://www.goofish.com/item?id={resolved_item_id}"
            live = check_items_availability(app_config, {resolved_item_id: target_url}).get(resolved_item_id)
            if live and live.get("checked") and not live.get("available"):
                reason = str(live.get("reason") or "sold_or_offshelf")
                db.mark_unavailable(resolved_item_id, reason)
                print(
                    json.dumps(
                        {"ok": True, "skipped_unavailable": True, "item_id": resolved_item_id, "reason": reason},
                        ensure_ascii=False,
                    )
                )
                return 0

    wecom_url, _ = load_wecom_bot_url(app_config)
    result = dispatch_notifications(
        title=title,
        message=message,
        url=url,
        score=score,
        alert=alert,
        windows_toast_enabled=app_config.notification.windows_toast,
        wecom_bot_url=wecom_url,
        pcurl_to_mobile=app_config.notification.pcurl_to_mobile,
        no_proxy=app_config.notification.no_proxy,
        inquiry_script=inquiry_script,
        bargain_script=bargain_script,
        scripts_mode=app_config.notification.wecom_scripts_mode,
        channel=channel,
        dry_run=dry_run,
    )

    if result.get("ok") and not dry_run and not alert:
        append_alert_log(
            app_config.storage.alerts_log,
            item_id=item_id or "manual",
            title=title,
            message=message,
            url=url,
            score=score,
            inquiry_script=inquiry_script,
            bargain_script=bargain_script,
        )
        if item_id:
            db.mark_notified(
                item_id,
                inquiry_script=inquiry_script,
                bargain_script=bargain_script,
            )

    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


def _cmd_apply(
    root_dir: Path,
    file_path: Path | None = None,
    dry_run: bool = False,
) -> int:
    app_config, db = _load_runtime(root_dir)
    target = file_path.resolve() if file_path else (root_dir / "data" / "decisions" / "pending.json")
    if not target.exists():
        print(
            json.dumps(
                {"ok": False, "error": f"Pending decision file not found: {target}"},
                ensure_ascii=False,
            )
        )
        return 1

    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"Invalid JSON in {target}: {exc}"}, ensure_ascii=False))
        return 1

    if not isinstance(payload, dict):
        print(json.dumps({"ok": False, "error": "Decision file root must be a JSON object"}, ensure_ascii=False))
        return 1

    marks_results: list[dict[str, Any]] = []
    blacklist_results: list[dict[str, Any]] = []
    notify_results: list[dict[str, Any]] = []
    errors: list[str] = []

    marks_score_map: dict[str, int] = {}
    for entry in payload.get("marks") or []:
        if not isinstance(entry, dict):
            errors.append("Invalid mark entry (expected object)")
            continue
        item_id = str(entry.get("item_id") or "").strip()
        decision = str(entry.get("decision") or "").strip()
        reason = str(entry.get("reason") or "").strip()
        score_raw = entry.get("score")
        score = int(score_raw) if score_raw is not None else None
        task_id = str(entry.get("task_id")).strip() if entry.get("task_id") else None
        if not item_id or decision not in ("approved", "rejected"):
            errors.append(f"Invalid mark entry: item_id={item_id!r}, decision={decision!r}")
            continue
        if score is not None:
            marks_score_map[item_id] = score
        updated = 0 if dry_run else db.mark_decision(item_id, decision, reason, score=score, task_id=task_id)
        marks_results.append(
            {"item_id": item_id, "decision": decision, "updated": updated, "dry_run": dry_run}
        )

    for entry in payload.get("blacklist") or []:
        if not isinstance(entry, dict):
            errors.append("Invalid blacklist entry (expected object)")
            continue
        kind = str(entry.get("kind") or "").strip()
        value = str(entry.get("value") or "").strip()
        reason = str(entry.get("reason") or "").strip()
        if kind not in ("seller", "item") or not value:
            errors.append(f"Invalid blacklist entry: kind={kind!r}, value={value!r}")
            continue
        if not dry_run:
            db.add_blacklist(kind, value, reason=reason)
        blacklist_results.append({"kind": kind, "value": value, "dry_run": dry_run})

    wecom_url, _ = load_wecom_bot_url(app_config)
    notifications_raw = payload.get("notifications") or []
    skipped_unavailable: list[dict[str, Any]] = []
    skipped_low_score: list[dict[str, Any]] = []
    min_notify_score = int(app_config.notification.min_notify_score)

    pre_unavailable: dict[str, str] = {}
    if not dry_run:
        live_check_targets: dict[str, str] = {}
        for entry in notifications_raw:
            if not isinstance(entry, dict) or bool(entry.get("alert", False)):
                continue
            eid = _resolve_notif_item_id(str(entry.get("item_id") or ""), str(entry.get("url") or ""))
            entry_score_raw = entry.get("score")
            eff_score = _resolve_effective_score(
                int(entry_score_raw) if entry_score_raw is not None else None,
                eid,
                db,
                marks_score_map,
            )
            if min_notify_score > 0 and eff_score is not None and eff_score < min_notify_score:
                continue
            if not eid:
                continue
            row = db.get_item(eid)
            if row and (
                row.get("followup_status") == "expired"
                or (row.get("detail") or {}).get("is_available") is False
            ):
                pre_unavailable[eid] = str(
                    (row.get("detail") or {}).get("unavailable_reason")
                    or row.get("filter_reason")
                    or "already_expired"
                )
                continue
            if app_config.notification.verify_available_before_notify:
                raw_url = str(entry.get("url") or "").strip()
                live_check_targets[eid] = raw_url or f"https://www.goofish.com/item?id={eid}"

        if live_check_targets:
            live_results = check_items_availability(app_config, live_check_targets)
            for eid, res in live_results.items():
                if res.get("checked") and not res.get("available"):
                    pre_unavailable[eid] = str(res.get("reason") or "sold_or_offshelf")

    for entry in notifications_raw:
        if not isinstance(entry, dict):
            errors.append("Invalid notification entry (expected object)")
            continue
        title = str(entry.get("title") or "").strip()
        message = str(entry.get("message") or "").strip()
        url = str(entry.get("url") or "").strip()
        item_id = str(entry.get("item_id") or "").strip()
        resolved_eid = _resolve_notif_item_id(item_id, url)
        score_raw = entry.get("score")
        score = int(score_raw) if score_raw is not None else None
        alert = bool(entry.get("alert", False))
        channel = str(entry.get("channel") or "all").strip() or "all"
        inquiry_script = str(entry.get("inquiry_script") or "").strip()
        bargain_script = str(entry.get("bargain_script") or "").strip()
        if not title or not message:
            errors.append(f"Invalid notification entry (missing title/message): item_id={item_id!r}")
            continue
        eff_score = _resolve_effective_score(score, resolved_eid, db, marks_score_map) if not alert else score
        if not alert and min_notify_score > 0 and eff_score is not None and eff_score < min_notify_score:
            if not dry_run and resolved_eid and (inquiry_script or bargain_script):
                db.save_item_scripts(
                    resolved_eid,
                    inquiry_script=inquiry_script,
                    bargain_script=bargain_script,
                )
            skipped_low_score.append(
                {
                    "item_id": resolved_eid or item_id,
                    "title": title,
                    "score": eff_score,
                    "min_notify_score": min_notify_score,
                }
            )
            continue
        if not dry_run and not alert and resolved_eid and resolved_eid in pre_unavailable:
            reason = pre_unavailable[resolved_eid]
            db.mark_unavailable(resolved_eid, reason)
            skipped_unavailable.append({"item_id": resolved_eid, "title": title, "reason": reason})
            continue
        res = dispatch_notifications(
            title=title,
            message=message,
            url=url,
            score=score,
            alert=alert,
            windows_toast_enabled=app_config.notification.windows_toast,
            wecom_bot_url=wecom_url,
            pcurl_to_mobile=app_config.notification.pcurl_to_mobile,
            no_proxy=app_config.notification.no_proxy,
            inquiry_script=inquiry_script,
            bargain_script=bargain_script,
            scripts_mode=app_config.notification.wecom_scripts_mode,
            channel=channel,
            dry_run=dry_run,
        )
        if res.get("ok") and not dry_run and not alert:
            append_alert_log(
                app_config.storage.alerts_log,
                item_id=item_id or "manual",
                title=title,
                message=message,
                url=url,
                score=score,
                inquiry_script=inquiry_script,
                bargain_script=bargain_script,
            )
            if item_id:
                db.mark_notified(
                    item_id,
                    inquiry_script=inquiry_script,
                    bargain_script=bargain_script,
                )
        if not res.get("ok"):
            errors.append(f"Notification failed for {item_id or title}: {res}")
        notify_results.append({"item_id": item_id, "title": title, **res})

    archived_to = ""
    if not dry_run:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        archive_path = target.parent / f"applied_{ts}.json"
        archive_path.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
        target.unlink()
        archived_to = str(archive_path)

    ok = len(errors) == 0
    print(
        json.dumps(
            {
                "ok": ok,
                "dry_run": dry_run,
                "marks_applied": len(marks_results),
                "blacklist_added": len(blacklist_results),
                "notifications_sent": len(notify_results),
                "notifications_skipped_unavailable": len(skipped_unavailable),
                "notifications_skipped_low_score": len(skipped_low_score),
                "marks": marks_results,
                "blacklist": blacklist_results,
                "notifications": notify_results,
                "skipped_unavailable": skipped_unavailable,
                "skipped_low_score": skipped_low_score,
                "archived_to": archived_to,
                "errors": errors,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if ok else 1


def _cmd_wecom(root_dir: Path, args: argparse.Namespace) -> int:
    app_config, _ = _load_runtime(root_dir)
    if args.wecom_cmd == "bind":
        raw_url = args.url.strip()
        if not is_valid_http_url(raw_url):
            print(
                json.dumps(
                    {"ok": False, "error": "无效的 Webhook 地址，需要以 https://qyapi.weixin.qq.com/ 开头"},
                    ensure_ascii=False,
                )
            )
            return 1
        path = save_wecom_bot_url(root_dir, raw_url)
        out: dict[str, Any] = {
            "ok": True,
            "path": str(path.resolve()),
            "masked_url": mask_webhook_url(raw_url),
        }
        if args.test:
            test_res = send_wecom_bot(
                raw_url,
                "Saltfish 企业微信绑定成功",
                "后续发现符合要求的闲鱼好物或触发验证告警，将同步推送到本群。",
                alert=True,
                pcurl_to_mobile=app_config.notification.pcurl_to_mobile,
                no_proxy=app_config.notification.no_proxy,
            )
            out["test_result"] = test_res
            if not test_res.get("ok"):
                out["ok"] = False
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 1

    if args.wecom_cmd == "status":
        url, source = load_wecom_bot_url(app_config)
        print(
            json.dumps(
                {
                    "bound": bool(url),
                    "source": source,
                    "masked_url": mask_webhook_url(url),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.wecom_cmd == "test":
        url, source = load_wecom_bot_url(app_config)
        if not url:
            print(json.dumps({"ok": False, "error": "尚未绑定企业微信机器人 Webhook"}, ensure_ascii=False))
            return 1
        res = send_wecom_bot(
            url,
            "Saltfish 企业微信连通性测试",
            f"通道正常（来源：{source}），后续将在发现好物时第一时间推送。",
            alert=True,
            pcurl_to_mobile=app_config.notification.pcurl_to_mobile,
            no_proxy=app_config.notification.no_proxy,
        )
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.wecom_cmd == "unbind":
        removed = clear_wecom_bot_url(root_dir)
        print(json.dumps({"ok": True, "removed": removed}, ensure_ascii=False))
        return 0

    return 1


def _cmd_watchlist(root_dir: Path) -> int:
    tasks = load_watchlist(root_dir / "watchlist.yaml")
    payload = [
        {
            "id": t.id,
            "name": t.name,
            "enabled": t.enabled,
            "keyword": t.keyword,
            "min_price": t.min_price,
            "max_price": t.max_price,
            "personal_only": t.personal_only,
            "free_shipping": t.free_shipping,
            "new_publish_option": t.new_publish_option,
            "region": t.region,
            "decision_mode": t.decision_mode,
            "cities": t.cities,
        }
        for t in tasks
    ]
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_history(root_dir: Path, status: str | None, limit: int) -> int:
    _, db = _load_runtime(root_dir)
    rows = db.list_history(status=status, limit=limit)
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


def _cmd_account(root_dir: Path, args: argparse.Namespace) -> int:
    app_config, db = _load_runtime(root_dir)
    accounts_dir = app_config.accounts.accounts_dir
    if args.account_cmd == "import":
        info = import_state_file(args.file, accounts_dir, name=args.name)
        db.clear_guard_state()
        print(json.dumps({"ok": True, **info}, ensure_ascii=False, indent=2))
        return 0
    if args.account_cmd == "import-header":
        header_text = args.file.read_text(encoding="utf-8") if args.file else (args.header or "")
        info = import_cookie_header(header_text, accounts_dir, name=args.name)
        db.clear_guard_state()
        print(json.dumps({"ok": True, **info}, ensure_ascii=False, indent=2))
        return 0
    if args.account_cmd == "list":
        files = list_account_files(accounts_dir)
        items = []
        for path in files:
            try:
                cookies = load_cookies_from_state_file(path)
                items.append(
                    {
                        "name": path.stem,
                        "path": str(path.resolve()),
                        "cookie_count": len(cookies),
                        "has_login_cookies": has_auth_cookie(cookies),
                    }
                )
            except Exception as exc:
                items.append({"name": path.stem, "path": str(path.resolve()), "error": str(exc)})
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0
    if args.account_cmd == "remove":
        target = accounts_dir / f"{args.name}.json"
        if not target.exists():
            print(json.dumps({"ok": False, "error": f"Account state not found: {args.name}"}, ensure_ascii=False))
            return 1
        target.unlink()
        print(json.dumps({"ok": True, "removed": args.name}, ensure_ascii=False))
        return 0
    return 1


def _cmd_blacklist(root_dir: Path, args: argparse.Namespace) -> int:
    _, db = _load_runtime(root_dir)
    if args.bl_cmd == "add":
        db.add_blacklist(args.kind, args.value, reason=args.reason)
        print(json.dumps({"ok": True, "kind": args.kind, "value": args.value}, ensure_ascii=False))
        return 0
    if args.bl_cmd == "remove":
        removed = db.remove_blacklist(args.kind, args.value)
        print(json.dumps({"ok": removed > 0, "removed": removed}, ensure_ascii=False))
        return 0 if removed > 0 else 1
    if args.bl_cmd == "list":
        print(json.dumps(db.list_blacklist(kind=args.kind), ensure_ascii=False, indent=2))
        return 0
    return 1


def _cmd_guard(root_dir: Path, args: argparse.Namespace) -> int:
    _, db = _load_runtime(root_dir)
    if args.guard_cmd == "status":
        print(json.dumps(db.list_guard_states(), ensure_ascii=False, indent=2))
        return 0
    if args.guard_cmd == "reset":
        cleared = db.clear_guard_state(args.task_id)
        print(json.dumps({"ok": True, "cleared": cleared}, ensure_ascii=False))
        return 0
    return 1


def _detect_lan_ipv4() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return ""


def _cmd_web(root_dir: Path, args: argparse.Namespace) -> int:
    if getattr(args, "web_cmd", None) == "set-password":
        from saltfish.web.auth import set_local_password

        pwd = args.password if args.password is not None else getpass.getpass("请输入新的本地 Web 登录密码（至少 4 位）：")
        try:
            set_local_password(root_dir, pwd.strip(), bump_version=True)
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 1
        print(json.dumps({"ok": True, "message": "本地 Web 密码已更新，所有旧会话已失效。"}, ensure_ascii=False))
        return 0

    import uvicorn
    from saltfish.web.app import create_app

    host = str(args.host or "0.0.0.0").strip()
    port = int(args.port or 8765)
    local_url = f"http://127.0.0.1:{port}"
    lan_ip = _detect_lan_ipv4() if host in ("0.0.0.0", "::", "") else ""

    print(f"Saltfish Web 已准备启动：{local_url}")
    if lan_ip:
        print(f"手机同局域网访问地址：http://{lan_ip}:{port}")
    app = create_app(root_dir)
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="saltfish", description="Local Antigravity + Chrome Xianyu monitor")
    parser.add_argument("--root", type=Path, default=_DEFAULT_ROOT, help="Project root directory")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="Open visible Chrome profile for manual Xianyu QR login")
    sub.add_parser("check-login", help="Check whether saved Chrome profile is logged in")

    scan_p = sub.add_parser("scan", help="Run two-stage scan on watchlist")
    scan_p.add_argument("--task", dest="task_id", default=None, help="Only scan specific task id")
    scan_p.add_argument("--dry-run", action="store_true", help="Do not write to SQLite")
    scan_p.add_argument("--guest", action="store_true", help="Force clean guest Chrome session without cookies")

    mark_p = sub.add_parser("mark", help="Record Antigravity decision for a candidate")
    mark_p.add_argument("--item-id", required=True)
    mark_p.add_argument("--decision", required=True, choices=["approved", "rejected"])
    mark_p.add_argument("--reason", required=True)
    mark_p.add_argument("--score", type=int, default=None)
    mark_p.add_argument("--task", dest="task_id", default=None)

    notify_p = sub.add_parser("notify", help="Send Windows Toast and/or WeCom notification")
    notify_p.add_argument("--title", required=True)
    notify_p.add_argument("--message", required=True)
    notify_p.add_argument("--url", default="")
    notify_p.add_argument("--item-id", default="")
    notify_p.add_argument("--score", type=int, default=None)
    notify_p.add_argument("--channel", default="all", choices=["all", "toast", "wecom"])
    notify_p.add_argument("--inquiry-script", default="", help="Concise seller inquiry script")
    notify_p.add_argument("--bargain-script", default="", help="Concise bargain script")
    notify_p.add_argument("--alert", action="store_true", help="System alert (skip recommended.md log)")
    notify_p.add_argument("--dry-run", action="store_true")

    apply_p = sub.add_parser("apply", help="Apply pending marks, blacklist, and notifications from JSON file")
    apply_p.add_argument("--file", type=Path, default=None, help="Path to pending decisions JSON (default: data/decisions/pending.json)")
    apply_p.add_argument("--dry-run", action="store_true", help="Validate without modifying DB, sending notifications, or archiving")

    wc_p = sub.add_parser("wecom", help="Bind or test Enterprise WeChat group robot notifications")
    wc_sub = wc_p.add_subparsers(dest="wecom_cmd", required=True)
    wc_bind = wc_sub.add_parser("bind", help="Bind WeCom group robot Webhook URL into data/secrets.json")
    wc_bind.add_argument("--url", required=True)
    wc_bind.add_argument("--test", action="store_true", help="Send a test message immediately after binding")
    wc_sub.add_parser("status", help="Show WeCom binding status (masked)")
    wc_sub.add_parser("test", help="Send a live test message to bound WeCom robot")
    wc_sub.add_parser("unbind", help="Clear bound WeCom webhook from data/secrets.json")

    sub.add_parser("watchlist", help="List tasks from watchlist.yaml")

    hist_p = sub.add_parser("history", help="Show recent recorded items from SQLite")
    hist_p.add_argument("--status", default=None)
    hist_p.add_argument("--limit", type=int, default=20)

    acc_p = sub.add_parser("account", help="Manage secondary account cookie state files")
    acc_sub = acc_p.add_subparsers(dest="account_cmd", required=True)
    acc_imp = acc_sub.add_parser("import", help="Import cookie state JSON (compatible with ai-goofish-monitor extension)")
    acc_imp.add_argument("file", type=Path)
    acc_imp.add_argument("--name", default=None)
    acc_imph = acc_sub.add_parser("import-header", help="Import raw Cookie header string into account JSON")
    acc_imph.add_argument("--name", default="default")
    acc_imph_src = acc_imph.add_mutually_exclusive_group(required=True)
    acc_imph_src.add_argument("--header", default=None)
    acc_imph_src.add_argument("--file", type=Path, default=None)
    acc_sub.add_parser("list", help="List imported account state files")
    acc_rm = acc_sub.add_parser("remove", help="Remove an imported account state file")
    acc_rm.add_argument("name")

    bl_p = sub.add_parser("blacklist", help="Manage seller/item blacklist")
    bl_sub = bl_p.add_subparsers(dest="bl_cmd", required=True)
    bl_add = bl_sub.add_parser("add")
    bl_add.add_argument("--kind", required=True, choices=["seller", "item"])
    bl_add.add_argument("--value", required=True)
    bl_add.add_argument("--reason", default="")
    bl_rm = bl_sub.add_parser("remove")
    bl_rm.add_argument("--kind", required=True, choices=["seller", "item"])
    bl_rm.add_argument("--value", required=True)
    bl_ls = bl_sub.add_parser("list")
    bl_ls.add_argument("--kind", default=None, choices=["seller", "item"])

    gd_p = sub.add_parser("guard", help="Inspect or reset FailureGuard circuit breaker")
    gd_sub = gd_p.add_subparsers(dest="guard_cmd", required=True)
    gd_sub.add_parser("status")
    gd_rst = gd_sub.add_parser("reset")
    gd_rst.add_argument("--task", dest="task_id", default=None)

    cl_p = sub.add_parser("cleanup", help="Remove expired rejected/filtered candidate image cache")
    cl_p.add_argument("--days", type=int, default=None, help="Retention days (defaults to config.yaml storage.candidate_retention_days)")
    cl_p.add_argument("--dry-run", action="store_true", help="Preview freed space without deleting files")

    ps_p = sub.add_parser("prune-sold", help="Check active recommended deals and archive sold/off-shelf items")
    ps_p.add_argument("--limit", type=int, default=None, help="Max active items to check in this batch")
    ps_p.add_argument("--force", action="store_true", help="Bypass sold_check_interval_hours cooldown")
    ps_p.add_argument("--dry-run", action="store_true", help="Preview without updating DB or deleting images")

    ocr_p = sub.add_parser("ocr-check", help="Run local OCR inspection on cached item images")
    ocr_grp = ocr_p.add_mutually_exclusive_group(required=True)
    ocr_grp.add_argument("--item-id", default=None, help="Single item ID to inspect")
    ocr_grp.add_argument("--all-recommended", action="store_true", help="Backfill OCR summary for all recommended items")
    ocr_p.add_argument("--profile", default="apple_phone", help="OCR profile override (default apple_phone)")

    web_p = sub.add_parser("web", help="Start local Web portal & admin console (or manage password)")
    web_p.add_argument("--host", default="0.0.0.0", help="Bind host (default 0.0.0.0 for LAN mobile access)")
    web_p.add_argument("--port", type=int, default=8765, help="Bind port (default 8765)")
    web_sub = web_p.add_subparsers(dest="web_cmd", required=False)
    web_pwd = web_sub.add_parser("set-password", help="Set or reset the local Web login password")
    web_pwd.add_argument("--password", default=None, help="New password (prompted interactively if omitted)")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    root_dir = args.root.resolve()

    if args.command == "login":
        return _cmd_login(root_dir)
    if args.command == "check-login":
        return _cmd_check_login(root_dir)
    if args.command == "scan":
        return _cmd_scan(root_dir, args.task_id, args.dry_run, args.guest)
    if args.command == "mark":
        return _cmd_mark(root_dir, args.item_id, args.decision, args.reason, args.score, args.task_id)
    if args.command == "notify":
        return _cmd_notify(
            root_dir,
            args.title,
            args.message,
            args.url,
            args.item_id,
            args.score,
            args.alert,
            args.channel,
            args.dry_run,
            args.inquiry_script,
            args.bargain_script,
        )
    if args.command == "apply":
        return _cmd_apply(root_dir, args.file, args.dry_run)
    if args.command == "wecom":
        return _cmd_wecom(root_dir, args)
    if args.command == "watchlist":
        return _cmd_watchlist(root_dir)
    if args.command == "history":
        return _cmd_history(root_dir, args.status, args.limit)
    if args.command == "account":
        return _cmd_account(root_dir, args)
    if args.command == "blacklist":
        return _cmd_blacklist(root_dir, args)
    if args.command == "guard":
        return _cmd_guard(root_dir, args)
    if args.command == "cleanup":
        from saltfish.cleanup import cleanup_old_candidates

        app_config, db = _load_runtime(root_dir)
        result = cleanup_old_candidates(app_config, db, retention_days=args.days, dry_run=args.dry_run)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "prune-sold":
        from saltfish.sold_pruner import prune_sold_deals

        app_config, db = _load_runtime(root_dir)
        result = prune_sold_deals(
            app_config,
            db,
            limit=args.limit,
            force=args.force,
            dry_run=args.dry_run,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "ocr-check":
        from saltfish.ocr_inspector import analyze_item_images_ocr
        from saltfish.web.routers.deals import resolve_local_image_paths

        app_config, db = _load_runtime(root_dir)
        task_map: dict[str, Any] = {}
        try:
            task_map = {t.id: t for t in load_watchlist(root_dir / "watchlist.yaml")}
        except Exception:
            pass

        if args.item_id:
            row = db.get_item(args.item_id)
            if row is None:
                print(json.dumps({"ok": False, "error": f"Item not found: {args.item_id}"}, ensure_ascii=False))
                return 1
            t_cfg = task_map.get(row["task_id"])
            profile = (t_cfg.ocr_profile if t_cfg and t_cfg.ocr_profile else args.profile) or "apple_phone"
            ex_words = t_cfg.exclude_words if t_cfg else []
            resolved_imgs = resolve_local_image_paths(row.get("local_images") or [], app_config.storage.candidates_dir)
            ocr_res = analyze_item_images_ocr(
                resolved_imgs,
                ocr_profile=profile,
                task_exclude_words=ex_words,
                auto_filter_hard_defects=False,
                strict_camera_defect=app_config.ocr.strict_camera_defect,
                max_images=app_config.ocr.max_images_to_scan,
                device=app_config.ocr.device,
                preprocess_images=app_config.ocr.preprocess_images,
            )
            db.update_ocr_summary(row["item_id"], ocr_res, task_id=row["task_id"])
            print(json.dumps({"ok": True, "item_id": row["item_id"], "ocr_summary": ocr_res}, ensure_ascii=False, indent=2))
            return 0

        rows, _ = db.list_items(statuses=["notified", "approved"], limit=200)
        processed = 0
        flagged: list[dict[str, Any]] = []
        for row in rows:
            t_cfg = task_map.get(row["task_id"])
            profile = (t_cfg.ocr_profile if t_cfg and t_cfg.ocr_profile else args.profile) or "apple_phone"
            ex_words = t_cfg.exclude_words if t_cfg else []
            resolved_imgs = resolve_local_image_paths(row.get("local_images") or [], app_config.storage.candidates_dir)
            if not resolved_imgs:
                continue
            ocr_res = analyze_item_images_ocr(
                resolved_imgs,
                ocr_profile=profile,
                task_exclude_words=ex_words,
                auto_filter_hard_defects=False,
                strict_camera_defect=app_config.ocr.strict_camera_defect,
                max_images=app_config.ocr.max_images_to_scan,
                device=app_config.ocr.device,
                preprocess_images=app_config.ocr.preprocess_images,
            )
            db.update_ocr_summary(row["item_id"], ocr_res, task_id=row["task_id"])
            processed += 1
            if ocr_res.get("hard_reject"):
                flagged.append({"item_id": row["item_id"], "reasons": ocr_res.get("hard_reject_reasons")})
        print(json.dumps({"ok": True, "processed": processed, "flagged_count": len(flagged), "flagged": flagged}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "web":
        return _cmd_web(root_dir, args)
    return 1
