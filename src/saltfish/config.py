"""Configuration and watchlist loading with validation."""

from __future__ import annotations

import errno
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

VALID_ACCOUNT_STRATEGIES = ("auto", "fixed", "rotate", "guest")
VALID_DECISION_MODES = ("ai", "keyword")
VALID_WECOM_SCRIPTS_MODES = ("inline", "split", "log_only")
VALID_OCR_DEVICES = ("auto", "gpu", "cpu")
VALID_OCR_PROFILES = ("", "apple_phone")


@dataclass(frozen=True)
class BrowserConfig:
    """Browser launch configuration."""

    channel: str = "chrome"
    executable_path: str = ""
    profile_dir: Path = Path("data/chrome-profile")
    start_minimized: bool = True
    viewport_width: int = 1366
    viewport_height: int = 900
    navigation_timeout_ms: int = 25000
    no_proxy: bool = True


@dataclass(frozen=True)
class AccountConfig:
    """Account pool and session strategy settings."""

    strategy: str = "auto"
    accounts_dir: Path = Path("data/accounts")
    cooldown_sec: int = 300


@dataclass(frozen=True)
class ScrapingConfig:
    """Scraping cadence, seller profile cache, and market history settings."""

    max_pages_per_task: int = 2
    adaptive_extra_pages: int = 1
    adaptive_page_new_ratio: float = 0.30
    recheck_price_drops: bool = True
    max_detail_per_task: int = 6
    high_value_burst_extra: int = 4
    max_detail_requests_per_task: int = 12
    max_images_per_item: int = 9
    delay_min_sec: float = 2.0
    delay_max_sec: float = 4.5
    sort_by: str = "latest"
    fetch_seller_profile: bool = True
    seller_profile_ttl_sec: int = 1800
    price_history_days: int = 30


@dataclass(frozen=True)
class GuardConfig:
    """FailureGuard circuit breaker settings."""

    failure_threshold: int = 2
    pause_seconds: int = 7200


@dataclass(frozen=True)
class StorageConfig:
    """Local persistence paths."""

    db_path: Path = Path("data/saltfish.db")
    candidates_dir: Path = Path("data/candidates")
    alerts_log: Path = Path("data/alerts/recommended.md")
    candidate_retention_days: int = 14


@dataclass(frozen=True)
class NotificationConfig:
    """Notification channel settings."""

    windows_toast: bool = True
    wecom_bot_url: str = ""
    pcurl_to_mobile: bool = True
    no_proxy: bool = True
    wecom_scripts_mode: str = "inline"
    verify_available_before_notify: bool = False
    min_notify_score: int = 8
    webhook_url: str = ""


@dataclass(frozen=True)
class MaintenanceConfig:
    """Automatic sold-item pruning and expired-cache cleanup settings."""

    auto_prune_sold_on_scan: bool = True
    sold_check_interval_hours: float = 4.0
    sold_check_batch_size: int = 15
    cleanup_expired_images: bool = True


@dataclass(frozen=True)
class OcrConfig:
    """Local OCR inspection settings."""

    enabled: bool = True
    auto_filter_hard_defects: bool = True
    strict_camera_defect: bool = True
    max_images_to_scan: int = 9
    device: str = "auto"
    preprocess_images: bool = True


@dataclass(frozen=True)
class AppConfig:
    """Top-level application configuration."""

    root_dir: Path
    browser: BrowserConfig
    accounts: AccountConfig
    scraping: ScrapingConfig
    guard: GuardConfig
    storage: StorageConfig
    notification: NotificationConfig
    ocr: OcrConfig = field(default_factory=OcrConfig)
    maintenance: MaintenanceConfig = field(default_factory=MaintenanceConfig)


@dataclass(frozen=True)
class WatchTask:
    """Single item monitoring definition from watchlist.yaml."""

    id: str
    name: str
    enabled: bool
    keyword: str
    min_price: float | None = None
    max_price: float | None = None
    personal_only: bool = False
    free_shipping: bool = False
    new_publish_option: str = ""
    region: str = ""
    decision_mode: str = "ai"
    keyword_rules: list[str] = field(default_factory=list)
    account_strategy: str = ""
    account_state_file: str = ""
    must_include_any: list[str] = field(default_factory=list)
    must_include_all: list[str] = field(default_factory=list)
    exclude_words: list[str] = field(default_factory=list)
    exclude_seller_tags: list[str] = field(default_factory=list)
    cities: list[str] = field(default_factory=list)
    max_pages: int | None = None
    ocr_profile: str = ""
    exclude_pickup_only: bool = False
    ai_criteria: str = ""


def _resolve_path(root_dir: Path, raw_path: str | Path) -> Path:
    path = Path(raw_path)
    if path.is_absolute():
        return path
    return (root_dir / path).resolve()


def _as_str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"Field '{field_name}' must be a list of strings.")
    return [str(item).strip() for item in value if str(item).strip()]


def _as_optional_float(value: Any, field_name: str) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Field '{field_name}' must be a number, got {value!r}.") from exc


def load_config(config_path: Path, root_dir: Path | None = None) -> AppConfig:
    """Load and validate config.yaml, resolving relative paths against root_dir."""
    resolved_config = config_path.resolve()
    base_dir = root_dir.resolve() if root_dir is not None else resolved_config.parent

    if not resolved_config.exists():
        raise FileNotFoundError(f"Config file not found: {resolved_config}")

    raw = yaml.safe_load(resolved_config.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("config.yaml root must be a mapping.")

    b_raw = raw.get("browser") or {}
    a_raw = raw.get("accounts") or {}
    s_raw = raw.get("scraping") or {}
    g_raw = raw.get("guard") or {}
    st_raw = raw.get("storage") or {}
    n_raw = raw.get("notification") or {}
    o_raw = raw.get("ocr") or {}
    m_raw = raw.get("maintenance") or {}

    browser = BrowserConfig(
        channel=str(b_raw.get("channel", "chrome") or "chrome"),
        executable_path=str(b_raw.get("executable_path", "") or ""),
        profile_dir=_resolve_path(base_dir, b_raw.get("profile_dir", "data/chrome-profile")),
        start_minimized=bool(b_raw.get("start_minimized", True)),
        viewport_width=int(b_raw.get("viewport_width", 1366)),
        viewport_height=int(b_raw.get("viewport_height", 900)),
        navigation_timeout_ms=int(b_raw.get("navigation_timeout_ms", 25000)),
        no_proxy=bool(b_raw.get("no_proxy", True)),
    )

    strategy = str(a_raw.get("strategy", "auto") or "auto").strip().lower()
    if strategy not in VALID_ACCOUNT_STRATEGIES:
        raise ValueError(
            f"Invalid accounts.strategy {strategy!r}; expected one of {VALID_ACCOUNT_STRATEGIES}."
        )
    accounts = AccountConfig(
        strategy=strategy,
        accounts_dir=_resolve_path(base_dir, a_raw.get("accounts_dir", "data/accounts")),
        cooldown_sec=max(0, int(a_raw.get("cooldown_sec", 300))),
    )

    delay_min = float(s_raw.get("delay_min_sec", 2.0))
    delay_max = float(s_raw.get("delay_max_sec", 4.5))
    if delay_min < 0 or delay_max < delay_min:
        raise ValueError("Invalid scraping delay range: require 0 <= delay_min_sec <= delay_max_sec.")

    max_detail = max(1, int(s_raw.get("max_detail_per_task", 6)))
    burst_extra = max(0, int(s_raw.get("high_value_burst_extra", 4)))
    raw_req_cap = s_raw.get("max_detail_requests_per_task")
    default_req_cap = max(12, max_detail + burst_extra)
    max_detail_requests = max(max_detail, int(raw_req_cap) if raw_req_cap is not None else default_req_cap)

    adaptive_ratio = float(s_raw.get("adaptive_page_new_ratio", 0.30))
    if not (0.0 <= adaptive_ratio <= 1.0):
        raise ValueError("Invalid scraping.adaptive_page_new_ratio: require 0.0 <= ratio <= 1.0.")

    scraping = ScrapingConfig(
        max_pages_per_task=max(1, int(s_raw.get("max_pages_per_task", 2))),
        adaptive_extra_pages=max(0, int(s_raw.get("adaptive_extra_pages", 1))),
        adaptive_page_new_ratio=adaptive_ratio,
        recheck_price_drops=bool(s_raw.get("recheck_price_drops", True)),
        max_detail_per_task=max_detail,
        high_value_burst_extra=burst_extra,
        max_detail_requests_per_task=max_detail_requests,
        max_images_per_item=max(0, int(s_raw.get("max_images_per_item", 9))),
        delay_min_sec=delay_min,
        delay_max_sec=delay_max,
        sort_by=str(s_raw.get("sort_by", "latest") or "latest"),
        fetch_seller_profile=bool(s_raw.get("fetch_seller_profile", True)),
        seller_profile_ttl_sec=max(0, int(s_raw.get("seller_profile_ttl_sec", 1800))),
        price_history_days=max(1, int(s_raw.get("price_history_days", 30))),
    )

    guard = GuardConfig(
        failure_threshold=max(1, int(g_raw.get("failure_threshold", 2))),
        pause_seconds=max(60, int(g_raw.get("pause_seconds", 7200))),
    )

    storage = StorageConfig(
        db_path=_resolve_path(base_dir, st_raw.get("db_path", "data/saltfish.db")),
        candidates_dir=_resolve_path(base_dir, st_raw.get("candidates_dir", "data/candidates")),
        alerts_log=_resolve_path(base_dir, st_raw.get("alerts_log", "data/alerts/recommended.md")),
        candidate_retention_days=max(0, int(st_raw.get("candidate_retention_days", 14))),
    )

    scripts_mode = str(n_raw.get("wecom_scripts_mode", "inline") or "inline").strip().lower()
    if scripts_mode not in VALID_WECOM_SCRIPTS_MODES:
        raise ValueError(
            f"Invalid notification.wecom_scripts_mode {scripts_mode!r}; expected one of {VALID_WECOM_SCRIPTS_MODES}."
        )

    min_notify_score = int(n_raw.get("min_notify_score", 8))
    if not (0 <= min_notify_score <= 10):
        raise ValueError("Invalid notification.min_notify_score: require 0 <= score <= 10.")

    notification = NotificationConfig(
        windows_toast=bool(n_raw.get("windows_toast", True)),
        wecom_bot_url=str(n_raw.get("wecom_bot_url", "") or "").strip(),
        pcurl_to_mobile=bool(n_raw.get("pcurl_to_mobile", True)),
        no_proxy=bool(n_raw.get("no_proxy", True)),
        wecom_scripts_mode=scripts_mode,
        verify_available_before_notify=bool(n_raw.get("verify_available_before_notify", False)),
        min_notify_score=min_notify_score,
        webhook_url=str(n_raw.get("webhook_url", "") or ""),
    )

    ocr_device = str(o_raw.get("device", "auto") or "auto").strip().lower()
    if ocr_device not in VALID_OCR_DEVICES:
        raise ValueError(
            f"Invalid ocr.device {ocr_device!r}; expected one of {VALID_OCR_DEVICES}."
        )

    ocr = OcrConfig(
        enabled=bool(o_raw.get("enabled", True)),
        auto_filter_hard_defects=bool(o_raw.get("auto_filter_hard_defects", True)),
        strict_camera_defect=bool(o_raw.get("strict_camera_defect", True)),
        max_images_to_scan=max(0, int(o_raw.get("max_images_to_scan", 9))),
        device=ocr_device,
        preprocess_images=bool(o_raw.get("preprocess_images", True)),
    )

    maintenance = MaintenanceConfig(
        auto_prune_sold_on_scan=bool(m_raw.get("auto_prune_sold_on_scan", True)),
        sold_check_interval_hours=max(0.0, float(m_raw.get("sold_check_interval_hours", 4.0))),
        sold_check_batch_size=max(1, int(m_raw.get("sold_check_batch_size", 15))),
        cleanup_expired_images=bool(m_raw.get("cleanup_expired_images", True)),
    )

    return AppConfig(
        root_dir=base_dir,
        browser=browser,
        accounts=accounts,
        scraping=scraping,
        guard=guard,
        storage=storage,
        notification=notification,
        ocr=ocr,
        maintenance=maintenance,
    )


def _validate_and_build_task(entry: dict[str, Any], idx: int, seen_ids: set[str]) -> WatchTask:
    if not isinstance(entry, dict):
        raise ValueError(f"Task at index {idx} must be a mapping.")

    task_id = str(entry.get("id", "")).strip()
    if not task_id:
        raise ValueError(f"Task at index {idx} is missing required 'id'.")
    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$", task_id):
        raise ValueError(
            f"Task id '{task_id}' must match ^[a-zA-Z0-9][a-zA-Z0-9_-]{{0,63}}$."
        )
    if task_id in seen_ids:
        raise ValueError(f"Duplicate task id: '{task_id}'.")
    seen_ids.add(task_id)

    keyword = str(entry.get("keyword", "")).strip()
    if not keyword:
        raise ValueError(f"Task '{task_id}' is missing required 'keyword'.")

    min_price = _as_optional_float(entry.get("min_price"), f"{task_id}.min_price")
    max_price = _as_optional_float(entry.get("max_price"), f"{task_id}.max_price")
    if min_price is not None and max_price is not None and min_price > max_price:
        raise ValueError(
            f"Task '{task_id}' has min_price ({min_price}) > max_price ({max_price})."
        )

    decision_mode = str(entry.get("decision_mode", "ai") or "ai").strip().lower()
    if decision_mode not in VALID_DECISION_MODES:
        raise ValueError(
            f"Task '{task_id}' has invalid decision_mode {decision_mode!r}; expected {VALID_DECISION_MODES}."
        )

    acct_strategy = str(entry.get("account_strategy", "") or "").strip().lower()
    if acct_strategy and acct_strategy not in VALID_ACCOUNT_STRATEGIES:
        raise ValueError(
            f"Task '{task_id}' has invalid account_strategy {acct_strategy!r}; expected {VALID_ACCOUNT_STRATEGIES}."
        )

    max_pages_raw = entry.get("max_pages")
    max_pages = int(max_pages_raw) if max_pages_raw not in (None, "") else None
    if max_pages is not None and max_pages < 1:
        raise ValueError(f"Task '{task_id}' max_pages must be >= 1.")

    ocr_profile = str(entry.get("ocr_profile", "") or "").strip().lower()
    if ocr_profile not in VALID_OCR_PROFILES:
        raise ValueError(
            f"Task '{task_id}' has invalid ocr_profile {ocr_profile!r}; expected one of {VALID_OCR_PROFILES}."
        )

    return WatchTask(
        id=task_id,
        name=str(entry.get("name") or task_id).strip(),
        enabled=bool(entry.get("enabled", True)),
        keyword=keyword,
        min_price=min_price,
        max_price=max_price,
        personal_only=bool(entry.get("personal_only", False)),
        free_shipping=bool(entry.get("free_shipping", False)),
        new_publish_option=str(entry.get("new_publish_option", "") or "").strip(),
        region=str(entry.get("region", "") or "").strip(),
        decision_mode=decision_mode,
        keyword_rules=_as_str_list(entry.get("keyword_rules"), f"{task_id}.keyword_rules"),
        account_strategy=acct_strategy,
        account_state_file=str(entry.get("account_state_file", "") or "").strip(),
        must_include_any=_as_str_list(entry.get("must_include_any"), f"{task_id}.must_include_any"),
        must_include_all=_as_str_list(entry.get("must_include_all"), f"{task_id}.must_include_all"),
        exclude_words=_as_str_list(entry.get("exclude_words"), f"{task_id}.exclude_words"),
        exclude_seller_tags=_as_str_list(
            entry.get("exclude_seller_tags"), f"{task_id}.exclude_seller_tags"
        ),
        cities=_as_str_list(entry.get("cities"), f"{task_id}.cities"),
        max_pages=max_pages,
        ocr_profile=ocr_profile,
        exclude_pickup_only=bool(entry.get("exclude_pickup_only", False)),
        ai_criteria=str(entry.get("ai_criteria", "") or "").strip(),
    )


def watch_task_to_dict(task: WatchTask) -> dict[str, Any]:
    """Serialize WatchTask in clean YAML-friendly field order."""
    data = asdict(task)
    if data["ai_criteria"] and not data["ai_criteria"].endswith("\n"):
        data["ai_criteria"] = data["ai_criteria"] + "\n"
    return data


def parse_watch_task(entry: dict[str, Any], existing_ids: set[str] | None = None) -> WatchTask:
    """Validate and construct a WatchTask from a JSON/YAML dictionary."""
    return _validate_and_build_task(entry, 0, set(existing_ids or set()))


class _YamlLiteralDumper(yaml.SafeDumper):
    pass


def _literal_str_representer(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_YamlLiteralDumper.add_representer(str, _literal_str_representer)


def _atomic_or_inplace_write(
    target: Path,
    content: str,
    *,
    tmp_path: Path | None = None,
    backup_path: Path | None = None,
) -> None:
    """Write validated content atomically, falling back to in-place write on Docker single-file bind mounts."""
    if backup_path is not None and target.exists():
        try:
            backup_path.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass

    if tmp_path is not None and tmp_path.exists():
        try:
            tmp_path.replace(target)
            return
        except OSError as exc:
            if exc.errno not in (errno.EBUSY, errno.EXDEV, errno.EPERM, errno.EACCES):
                raise
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    target.write_text(content, encoding="utf-8")


def save_watchlist(watchlist_path: Path, tasks: list[WatchTask]) -> Path:
    """Validate, backup, and atomically write watchlist.yaml."""
    resolved = watchlist_path.resolve()
    seen_ids: set[str] = set()
    serialized: list[dict[str, Any]] = []
    for idx, task in enumerate(tasks):
        dumped = watch_task_to_dict(task)
        _validate_and_build_task(dumped, idx, seen_ids)
        serialized.append(dumped)

    yaml_text = yaml.dump(
        {"tasks": serialized},
        Dumper=_YamlLiteralDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )
    header = (
        "# Saltfish 闲鱼好物监控清单\n"
        "# 你可以直接编辑此文件，通过管理端网页修改，或用自然语言让 Antigravity 增删改。\n\n"
    )
    full_text = header + yaml_text
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = resolved.with_suffix(".yaml.tmp")
    tmp_path.write_text(full_text, encoding="utf-8")

    # Round-trip validate before replacing
    try:
        load_watchlist(tmp_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    _atomic_or_inplace_write(
        resolved,
        full_text,
        tmp_path=tmp_path,
        backup_path=resolved.with_suffix(".yaml.bak"),
    )
    return resolved


def save_config_sections(
    config_path: Path,
    updates: dict[str, dict[str, Any]],
    root_dir: Path | None = None,
) -> AppConfig:
    """Safely merge allowed config sections, validate via load_config, backup, and atomically write."""
    resolved = config_path.resolve()
    base_dir = root_dir.resolve() if root_dir is not None else resolved.parent
    raw: dict[str, Any] = {}
    if resolved.exists():
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ValueError("config.yaml root must be a mapping.")

    allowed_sections: dict[str, set[str]] = {
        "accounts": {"strategy", "cooldown_sec"},
        "scraping": {
            "max_pages_per_task",
            "adaptive_extra_pages",
            "adaptive_page_new_ratio",
            "recheck_price_drops",
            "max_detail_per_task",
            "high_value_burst_extra",
            "max_detail_requests_per_task",
            "max_images_per_item",
            "delay_min_sec",
            "delay_max_sec",
            "sort_by",
            "fetch_seller_profile",
            "seller_profile_ttl_sec",
            "price_history_days",
        },
        "guard": {"failure_threshold", "pause_seconds"},
        "notification": {
            "windows_toast",
            "pcurl_to_mobile",
            "no_proxy",
            "wecom_scripts_mode",
            "verify_available_before_notify",
            "min_notify_score",
            "webhook_url",
        },
        "browser": {"start_minimized", "navigation_timeout_ms", "no_proxy"},
        "storage": {"candidate_retention_days"},
        "ocr": {
            "enabled",
            "auto_filter_hard_defects",
            "strict_camera_defect",
            "max_images_to_scan",
            "device",
            "preprocess_images",
        },
        "maintenance": {
            "auto_prune_sold_on_scan",
            "sold_check_interval_hours",
            "sold_check_batch_size",
            "cleanup_expired_images",
        },
    }

    merged = json.loads(json.dumps(raw))
    for section, patch in (updates or {}).items():
        if section not in allowed_sections or not isinstance(patch, dict):
            continue
        sec_obj = dict(merged.get(section) or {})
        for key, value in patch.items():
            if key in allowed_sections[section] and value is not None:
                sec_obj[key] = value
        merged[section] = sec_obj

    yaml_text = yaml.dump(
        merged,
        Dumper=_YamlLiteralDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
    )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = resolved.with_suffix(".yaml.tmp")
    tmp_path.write_text(yaml_text, encoding="utf-8")
    try:
        validated = load_config(tmp_path, root_dir=base_dir)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    _atomic_or_inplace_write(
        resolved,
        yaml_text,
        tmp_path=tmp_path,
        backup_path=resolved.with_suffix(".yaml.bak"),
    )
    return validated


def load_watchlist(watchlist_path: Path) -> list[WatchTask]:
    """Load and validate watchlist.yaml."""
    resolved = watchlist_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Watchlist file not found: {resolved}")

    raw = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("watchlist.yaml root must be a mapping containing 'tasks'.")

    tasks_raw = raw.get("tasks") or []
    if not isinstance(tasks_raw, list):
        raise ValueError("watchlist.yaml 'tasks' must be a list.")

    seen_ids: set[str] = set()
    tasks: list[WatchTask] = []
    for idx, entry in enumerate(tasks_raw):
        tasks.append(_validate_and_build_task(entry, idx, seen_ids))

    return tasks


def _secrets_file_path(root_dir: Path) -> Path:
    return root_dir / "data" / "secrets.json"


def _read_secrets(root_dir: Path) -> dict[str, Any]:
    path = _secrets_file_path(root_dir)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def mask_webhook_url(url: str) -> str:
    """Mask webhook query key so secrets are never leaked in CLI output or logs."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    return re.sub(
        r"(key=)([^&\s]+)",
        lambda m: f"{m.group(1)}****{m.group(2)[-4:]}" if len(m.group(2)) > 4 else f"{m.group(1)}****",
        cleaned,
    )


def load_wecom_bot_url(app_config: AppConfig) -> tuple[str, str]:
    """Return (wecom_bot_url, source) checking secrets.json -> config.yaml -> env."""
    secrets = _read_secrets(app_config.root_dir)
    from_secrets = str(secrets.get("wecom_bot_url") or "").strip()
    if from_secrets:
        return from_secrets, "secrets.json"

    from_cfg = str(app_config.notification.wecom_bot_url or "").strip()
    if from_cfg:
        return from_cfg, "config.yaml"

    for env_key in ("SALTFISH_WECOM_BOT_URL", "WX_BOT_URL"):
        val = str(os.getenv(env_key) or "").strip()
        if val:
            return val, f"env:{env_key}"

    return "", "none"


def _write_secrets(root_dir: Path, secrets: dict[str, Any]) -> Path:
    path = _secrets_file_path(root_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(secrets, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)
    return path


def load_web_auth(root_dir: Path) -> dict[str, Any]:
    """Load local Web auth metadata (`password_hash`, `salt`, `session_secret`, `token_version`)."""
    secrets = _read_secrets(root_dir)
    raw = secrets.get("web_auth")
    return dict(raw) if isinstance(raw, dict) else {}


def save_web_auth(root_dir: Path, auth_data: dict[str, Any]) -> Path:
    """Persist Web auth metadata inside gitignored data/secrets.json."""
    secrets = _read_secrets(root_dir)
    secrets["web_auth"] = dict(auth_data)
    return _write_secrets(root_dir, secrets)


def save_wecom_bot_url(root_dir: Path, url: str) -> Path:
    """Persist wecom_bot_url inside gitignored data/secrets.json."""
    secrets = _read_secrets(root_dir)
    secrets["wecom_bot_url"] = url.strip()
    return _write_secrets(root_dir, secrets)


def clear_wecom_bot_url(root_dir: Path) -> bool:
    """Remove wecom_bot_url from data/secrets.json."""
    path = _secrets_file_path(root_dir)
    if not path.exists():
        return False
    secrets = _read_secrets(root_dir)
    if "wecom_bot_url" not in secrets:
        return False
    secrets.pop("wecom_bot_url", None)
    _write_secrets(root_dir, secrets)
    return True
