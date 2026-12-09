"""SQLite persistence for items, seller profile TTL cache, price snapshots, blacklist, and FailureGuard."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

VALID_FOLLOWUP_STATUSES = (
    "to_contact",
    "chatted",
    "bargaining",
    "bought",
    "expired",
    "dismissed",
)

_SAFE_JSON_DEFAULTS: tuple[tuple[str, str, Any], ...] = (
    ("seller_tags_json", "seller_tags", []),
    ("detail_json", "detail", {}),
    ("market_json", "market", {}),
    ("seller_profile_json", "seller_profile", {}),
    ("local_images_json", "local_images", []),
    ("ocr_summary_json", "ocr_summary", {}),
)


def _decode_item_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for src_key, dst_key, fallback in _SAFE_JSON_DEFAULTS:
        raw = data.get(src_key)
        try:
            parsed = json.loads(raw) if raw else fallback
            data[dst_key] = parsed if type(parsed) is type(fallback) else fallback
        except Exception:
            data[dst_key] = fallback
    return data


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Database:
    """Thin SQLite wrapper for Saltfish deduplication, cache, and audit trail."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS items (
                    item_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    price REAL,
                    price_raw TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT '',
                    seller_id TEXT NOT NULL DEFAULT '',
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
                    market_json TEXT NOT NULL DEFAULT '{}',
                    seller_profile_json TEXT NOT NULL DEFAULT '{}',
                    local_images_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (task_id, item_id)
                );

                CREATE INDEX IF NOT EXISTS idx_items_status_seen
                ON items (status, last_seen_at DESC);

                CREATE INDEX IF NOT EXISTS idx_items_item_id
                ON items (item_id);

                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS seller_profiles (
                    seller_id TEXT PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    fetched_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS price_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    keyword TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    price REAL NOT NULL,
                    run_id TEXT NOT NULL,
                    snapshot_time TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_price_snapshots_kw_time
                ON price_snapshots (keyword, snapshot_time DESC);

                CREATE TABLE IF NOT EXISTS blacklist (
                    kind TEXT NOT NULL,
                    value TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (kind, value)
                );

                CREATE TABLE IF NOT EXISTS failure_guard (
                    task_id TEXT PRIMARY KEY,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    last_reason TEXT NOT NULL DEFAULT '',
                    last_failure_at TEXT NOT NULL DEFAULT '',
                    paused_until TEXT NOT NULL DEFAULT '',
                    last_notified_date TEXT NOT NULL DEFAULT '',
                    state_fingerprint TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS maintenance_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                """
            )

            # Safe migration for existing databases missing newly added columns
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(items)").fetchall()
            }
            for col_name, col_def in (
                ("seller_id", "TEXT NOT NULL DEFAULT ''"),
                ("market_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("seller_profile_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("inquiry_script", "TEXT NOT NULL DEFAULT ''"),
                ("bargain_script", "TEXT NOT NULL DEFAULT ''"),
                ("followup_status", "TEXT NOT NULL DEFAULT 'to_contact'"),
                ("user_note", "TEXT NOT NULL DEFAULT ''"),
                ("notified_at", "TEXT NOT NULL DEFAULT ''"),
                ("ocr_summary_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("availability_checked_at", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE items ADD COLUMN {col_name} {col_def}")

    def is_seen(self, task_id: str, item_id: str) -> bool:
        """Return True if (task_id, item_id) was already recorded."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM items WHERE task_id = ? AND item_id = ?",
                (task_id, item_id),
            ).fetchone()
            return row is not None

    def should_recheck_price_drop(
        self,
        task_id: str,
        item_id: str,
        new_price: float | None,
        min_price: float | None = None,
        max_price: float | None = None,
    ) -> bool:
        """Return True if an item previously filtered for price_above_max now fits the task budget."""
        if new_price is None:
            return False
        if min_price is not None and new_price < min_price:
            return False
        if max_price is not None and new_price > max_price:
            return False

        with self._connect() as conn:
            row = conn.execute(
                "SELECT status, filter_reason FROM items WHERE task_id = ? AND item_id = ?",
                (str(task_id), str(item_id)),
            ).fetchone()
        if not row or row["status"] != "filtered_out":
            return False
        reason = str(row["filter_reason"] or "")
        return reason.startswith("price_above_max:") or reason.startswith("detail_price_above_max:")

    def upsert_item(
        self,
        *,
        task_id: str,
        item: dict[str, Any],
        status: str,
        filter_reason: str = "",
        detail: dict[str, Any] | None = None,
        market: dict[str, Any] | None = None,
        seller_profile: dict[str, Any] | None = None,
        local_images: list[str] | None = None,
        ocr_summary: dict[str, Any] | None = None,
    ) -> None:
        """Insert or update an item record."""
        now = _utc_now_iso()
        seller_tags_json = json.dumps(item.get("seller_tags") or [], ensure_ascii=False)
        detail_json = json.dumps(detail or {}, ensure_ascii=False)
        market_json = json.dumps(market or {}, ensure_ascii=False)
        seller_profile_json = json.dumps(seller_profile or {}, ensure_ascii=False)
        images_json = json.dumps(local_images or [], ensure_ascii=False)
        ocr_json = json.dumps(ocr_summary or {}, ensure_ascii=False)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO items (
                    item_id, task_id, title, price, price_raw, city,
                    seller_id, seller_nick, seller_tags_json, item_url, cover_url,
                    first_seen_at, last_seen_at, status, filter_reason,
                    detail_json, market_json, seller_profile_json, local_images_json,
                    ocr_summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id, item_id) DO UPDATE SET
                    title = excluded.title,
                    price = excluded.price,
                    price_raw = excluded.price_raw,
                    city = excluded.city,
                    seller_id = excluded.seller_id,
                    seller_nick = excluded.seller_nick,
                    seller_tags_json = excluded.seller_tags_json,
                    item_url = excluded.item_url,
                    cover_url = excluded.cover_url,
                    last_seen_at = excluded.last_seen_at,
                    status = excluded.status,
                    filter_reason = excluded.filter_reason,
                    detail_json = excluded.detail_json,
                    market_json = excluded.market_json,
                    seller_profile_json = excluded.seller_profile_json,
                    local_images_json = excluded.local_images_json,
                    ocr_summary_json = excluded.ocr_summary_json
                """,
                (
                    str(item["item_id"]),
                    task_id,
                    str(item.get("title") or ""),
                    item.get("price"),
                    str(item.get("price_raw") or ""),
                    str(item.get("city") or ""),
                    str(item.get("seller_id") or ""),
                    str(item.get("seller_nick") or ""),
                    seller_tags_json,
                    str(item.get("item_url") or ""),
                    str(item.get("cover_url") or ""),
                    now,
                    now,
                    status,
                    filter_reason,
                    detail_json,
                    market_json,
                    seller_profile_json,
                    images_json,
                    ocr_json,
                ),
            )

    def mark_decision(
        self,
        item_id: str,
        decision: str,
        reason: str,
        score: int | None = None,
        task_id: str | None = None,
    ) -> int:
        """Update agent review decision (`approved` or `rejected`). Returns updated row count."""
        if decision not in ("approved", "rejected"):
            raise ValueError(f"Invalid decision {decision!r}; expected 'approved' or 'rejected'.")

        now = _utc_now_iso()
        with self._connect() as conn:
            if task_id:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET status = ?, agent_reason = ?, agent_score = ?, last_seen_at = ?
                    WHERE item_id = ? AND task_id = ?
                    """,
                    (decision, reason, score, now, item_id, task_id),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET status = ?, agent_reason = ?, agent_score = ?, last_seen_at = ?
                    WHERE item_id = ?
                    """,
                    (decision, reason, score, now, item_id),
                )
            return cur.rowcount

    def save_item_scripts(
        self,
        item_id: str,
        *,
        inquiry_script: str = "",
        bargain_script: str = "",
        task_id: str | None = None,
    ) -> int:
        """Persist inquiry/bargain scripts for an item without marking it notified."""
        inq = inquiry_script.strip()
        barg = bargain_script.strip()
        if not inq and not barg:
            return 0
        with self._connect() as conn:
            if task_id:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET inquiry_script = CASE WHEN ? != '' THEN ? ELSE inquiry_script END,
                        bargain_script = CASE WHEN ? != '' THEN ? ELSE bargain_script END
                    WHERE item_id = ? AND task_id = ?
                    """,
                    (inq, inq, barg, barg, item_id, task_id),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET inquiry_script = CASE WHEN ? != '' THEN ? ELSE inquiry_script END,
                        bargain_script = CASE WHEN ? != '' THEN ? ELSE bargain_script END
                    WHERE item_id = ?
                    """,
                    (inq, inq, barg, barg, item_id),
                )
            return cur.rowcount

    def mark_notified(
        self,
        item_id: str,
        task_id: str | None = None,
        *,
        inquiry_script: str = "",
        bargain_script: str = "",
    ) -> int:
        """Mark an item as notified and persist optional inquiry/bargain scripts."""
        now = _utc_now_iso()
        inq = inquiry_script.strip()
        barg = bargain_script.strip()
        with self._connect() as conn:
            if task_id:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET status = 'notified',
                        last_seen_at = ?,
                        notified_at = CASE WHEN notified_at = '' THEN ? ELSE notified_at END,
                        inquiry_script = CASE WHEN ? != '' THEN ? ELSE inquiry_script END,
                        bargain_script = CASE WHEN ? != '' THEN ? ELSE bargain_script END
                    WHERE item_id = ? AND task_id = ?
                    """,
                    (now, now, inq, inq, barg, barg, item_id, task_id),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET status = 'notified',
                        last_seen_at = ?,
                        notified_at = CASE WHEN notified_at = '' THEN ? ELSE notified_at END,
                        inquiry_script = CASE WHEN ? != '' THEN ? ELSE inquiry_script END,
                        bargain_script = CASE WHEN ? != '' THEN ? ELSE bargain_script END
                    WHERE item_id = ?
                    """,
                    (now, now, inq, inq, barg, barg, item_id),
                )
            return cur.rowcount

    def mark_unavailable(self, item_id: str, reason: str, task_id: str | None = None) -> int:
        """Mark an item as sold/off-shelf (`filtered_out` + `followup_status='expired'`)."""
        now = _utc_now_iso()
        cleaned = (reason or "sold_or_offshelf").strip()
        filter_reason = cleaned if cleaned.startswith("item_unavailable:") else f"item_unavailable:{cleaned}"
        with self._connect() as conn:
            if task_id:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET status = 'filtered_out',
                        filter_reason = ?,
                        followup_status = 'expired',
                        last_seen_at = ?
                    WHERE item_id = ? AND task_id = ?
                    """,
                    (filter_reason, now, item_id, task_id),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE items
                    SET status = 'filtered_out',
                        filter_reason = ?,
                        followup_status = 'expired',
                        last_seen_at = ?
                    WHERE item_id = ?
                    """,
                    (filter_reason, now, item_id),
                )
            return cur.rowcount

    def list_items(
        self,
        *,
        statuses: list[str] | None = None,
        task_id: str | None = None,
        followup_status: str | None = None,
        exclude_followup_statuses: list[str] | None = None,
        search: str = "",
        sort_by: str = "latest",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Query items with parsed JSON payloads for the Web portal."""
        clauses: list[str] = []
        params: list[Any] = []

        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        if task_id:
            clauses.append("task_id = ?")
            params.append(task_id)
        if followup_status:
            clauses.append("followup_status = ?")
            params.append(followup_status)
        if exclude_followup_statuses:
            placeholders = ", ".join("?" for _ in exclude_followup_statuses)
            clauses.append(f"followup_status NOT IN ({placeholders})")
            params.extend(exclude_followup_statuses)
        cleaned_q = search.strip()
        if cleaned_q:
            like = f"%{cleaned_q}%"
            clauses.append(
                "(title LIKE ? OR agent_reason LIKE ? OR seller_nick LIKE ? OR user_note LIKE ? OR item_id LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        if sort_by == "score":
            order_sql = "ORDER BY COALESCE(agent_score, -1) DESC, last_seen_at DESC"
        else:
            order_sql = "ORDER BY CASE WHEN notified_at != '' THEN notified_at ELSE last_seen_at END DESC, last_seen_at DESC"

        with self._connect() as conn:
            total = int(
                conn.execute(f"SELECT COUNT(*) FROM items {where_sql}", params).fetchone()[0]
            )
            rows = conn.execute(
                f"""
                SELECT * FROM items
                {where_sql}
                {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, max(1, min(limit, 200)), max(0, offset)],
            ).fetchall()

        return [_decode_item_row(r) for r in rows], total

    def get_item(self, item_id: str, task_id: str | None = None) -> dict[str, Any] | None:
        """Fetch a single item with full parsed JSON fields."""
        with self._connect() as conn:
            if task_id:
                row = conn.execute(
                    "SELECT * FROM items WHERE item_id = ? AND task_id = ?",
                    (item_id, task_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM items WHERE item_id = ? ORDER BY last_seen_at DESC LIMIT 1",
                    (item_id,),
                ).fetchone()
        return _decode_item_row(row) if row is not None else None

    def update_followup(
        self,
        item_id: str,
        *,
        followup_status: str | None = None,
        user_note: str | None = None,
        task_id: str | None = None,
    ) -> int:
        """Update user follow-up status and/or personal note for an item."""
        if followup_status is not None and followup_status not in VALID_FOLLOWUP_STATUSES:
            raise ValueError(
                f"Invalid followup_status {followup_status!r}; expected one of {VALID_FOLLOWUP_STATUSES}."
            )
        sets: list[str] = []
        params: list[Any] = []
        if followup_status is not None:
            sets.append("followup_status = ?")
            params.append(followup_status)
        if user_note is not None:
            sets.append("user_note = ?")
            params.append(user_note)
        if not sets:
            return 0

        with self._connect() as conn:
            if task_id:
                cur = conn.execute(
                    f"UPDATE items SET {', '.join(sets)} WHERE item_id = ? AND task_id = ?",
                    [*params, item_id, task_id],
                )
            else:
                cur = conn.execute(
                    f"UPDATE items SET {', '.join(sets)} WHERE item_id = ?",
                    [*params, item_id],
                )
            return cur.rowcount

    def dismiss_items_by_seller(self, seller_id: str = "", seller_nick: str = "") -> int:
        """Mark active follow-up items from a blacklisted seller as dismissed."""
        clauses: list[str] = []
        params: list[Any] = []
        if seller_id.strip():
            clauses.append("seller_id = ?")
            params.append(seller_id.strip())
        if seller_nick.strip():
            clauses.append("seller_nick = ?")
            params.append(seller_nick.strip())
        if not clauses:
            return 0

        with self._connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE items
                SET followup_status = 'dismissed'
                WHERE ({' OR '.join(clauses)})
                  AND followup_status IN ('to_contact', 'chatted', 'bargaining')
                """,
                params,
            )
            return cur.rowcount

    def get_deal_counts(self, *, task_id: str | None = None) -> dict[str, int]:
        """Return follow-up counts for recommended deals plus pending_review count."""
        counts: dict[str, int] = {status: 0 for status in VALID_FOLLOWUP_STATUSES}
        counts["recommended_total"] = 0
        counts["pending_review"] = 0

        task_clause = "AND task_id = ?" if task_id else ""
        task_params = [task_id] if task_id else []
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT followup_status, COUNT(*) AS cnt
                FROM items
                WHERE status IN ('notified', 'approved') {task_clause}
                GROUP BY followup_status
                """,
                task_params,
            ).fetchall()
            for row in rows:
                st = str(row["followup_status"] or "to_contact")
                cnt = int(row["cnt"])
                if st in counts:
                    counts[st] = cnt
                counts["recommended_total"] += cnt

            pending_row = conn.execute(
                f"SELECT COUNT(*) FROM items WHERE status = 'pending_review' {task_clause}",
                task_params,
            ).fetchone()
            counts["pending_review"] = int(pending_row[0]) if pending_row else 0
            counts["active_total"] = max(
                0,
                counts["recommended_total"] - counts.get("expired", 0) - counts.get("dismissed", 0),
            )
        return counts

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        """List historical scan runs ordered newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id, started_at, finished_at, status, summary_json FROM runs ORDER BY started_at DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["summary"] = json.loads(item.get("summary_json") or "{}")
            except Exception:
                item["summary"] = {}
            out.append(item)
        return out

    def backfill_scripts_from_decisions(self, decisions_dir: Path) -> int:
        """Best-effort backfill of inquiry/bargain scripts from archived applied_*.json files."""
        if not decisions_dir.exists():
            return 0
        updated_count = 0
        files = sorted(decisions_dir.glob("applied_*.json"))
        if not files:
            return 0

        with self._connect() as conn:
            for file_path in files:
                try:
                    payload = json.loads(file_path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(payload, dict):
                    continue
                for entry in payload.get("notifications") or []:
                    if not isinstance(entry, dict):
                        continue
                    item_id = str(entry.get("item_id") or "").strip()
                    inq = str(entry.get("inquiry_script") or "").strip()
                    barg = str(entry.get("bargain_script") or "").strip()
                    if not item_id or (not inq and not barg):
                        continue
                    cur = conn.execute(
                        """
                        UPDATE items
                        SET inquiry_script = CASE WHEN inquiry_script = '' AND ? != '' THEN ? ELSE inquiry_script END,
                            bargain_script = CASE WHEN bargain_script = '' AND ? != '' THEN ? ELSE bargain_script END
                        WHERE item_id = ?
                        """,
                        (inq, inq, barg, barg, item_id),
                    )
                    if cur.rowcount > 0:
                        updated_count += cur.rowcount
        return updated_count

    def record_run(
        self,
        *,
        run_id: str,
        started_at: str,
        finished_at: str,
        status: str,
        summary: dict[str, Any],
    ) -> None:
        """Persist scan run metadata."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runs (run_id, started_at, finished_at, status, summary_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, started_at, finished_at, status, json.dumps(summary, ensure_ascii=False)),
            )

    def list_history(self, status: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """Fetch recent items ordered by last_seen_at descending."""
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    """
                    SELECT item_id, task_id, title, price, price_raw, city, seller_id, seller_nick,
                           item_url, status, filter_reason, agent_reason, agent_score,
                           first_seen_at, last_seen_at
                    FROM items
                    WHERE status = ?
                    ORDER BY last_seen_at DESC
                    LIMIT ?
                    """,
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT item_id, task_id, title, price, price_raw, city, seller_id, seller_nick,
                           item_url, status, filter_reason, agent_reason, agent_score,
                           first_seen_at, last_seen_at
                    FROM items
                    ORDER BY last_seen_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    # --- Seller Profile TTL Cache ---

    def get_cached_seller_profile(
        self,
        seller_id: str,
        ttl_sec: int,
        *,
        now_ts: float | None = None,
    ) -> dict[str, Any] | None:
        """Return cached seller profile if not expired, otherwise None."""
        if not seller_id or ttl_sec <= 0:
            return None
        current = time.time() if now_ts is None else now_ts
        with self._connect() as conn:
            row = conn.execute(
                "SELECT profile_json, fetched_at FROM seller_profiles WHERE seller_id = ?",
                (str(seller_id),),
            ).fetchone()
        if not row:
            return None
        if current - float(row["fetched_at"]) > ttl_sec:
            return None
        try:
            data = json.loads(row["profile_json"])
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def save_seller_profile(
        self,
        seller_id: str,
        profile: dict[str, Any],
        *,
        now_ts: float | None = None,
    ) -> None:
        """Persist seller profile snapshot with timestamp."""
        if not seller_id:
            return
        current = time.time() if now_ts is None else now_ts
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO seller_profiles (seller_id, profile_json, fetched_at)
                VALUES (?, ?, ?)
                """,
                (str(seller_id), json.dumps(profile, ensure_ascii=False), float(current)),
            )

    # --- Price Snapshots ---

    def record_price_snapshots(
        self,
        *,
        keyword: str,
        items: list[dict[str, Any]],
        run_id: str,
        snapshot_time: str | None = None,
    ) -> int:
        """Store valid item prices from a search run for historical market comparison."""
        ts = snapshot_time or _utc_now_iso()
        rows: list[tuple[str, str, float, str, str]] = []
        seen_ids: set[str] = set()
        for item in items:
            iid = str(item.get("item_id") or "").strip()
            price = item.get("price")
            if not iid or iid in seen_ids or price is None or float(price) <= 0:
                continue
            seen_ids.add(iid)
            rows.append((keyword, iid, float(price), run_id, ts))

        if not rows:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO price_snapshots (keyword, item_id, price, run_id, snapshot_time)
                VALUES (?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def load_recent_prices(
        self,
        keyword: str,
        days: int = 30,
        *,
        now_dt: datetime | None = None,
    ) -> list[float]:
        """Load latest recorded price per unique item for keyword within recent `days`."""
        ref = now_dt or datetime.now(timezone.utc).astimezone()
        cutoff = (ref - timedelta(days=days)).isoformat(timespec="seconds")
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT item_id, price
                FROM price_snapshots
                WHERE keyword = ? AND snapshot_time >= ?
                ORDER BY id DESC
                """,
                (keyword, cutoff),
            ).fetchall()
        latest_by_item: dict[str, float] = {}
        for row in rows:
            iid = str(row["item_id"])
            if iid not in latest_by_item:
                latest_by_item[iid] = float(row["price"])
        return list(latest_by_item.values())

    # --- Blacklist ---

    def add_blacklist(self, kind: str, value: str, reason: str = "") -> None:
        if kind not in ("seller", "item"):
            raise ValueError("Blacklist kind must be 'seller' or 'item'.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Blacklist value cannot be empty.")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO blacklist (kind, value, reason, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (kind, cleaned, reason.strip(), _utc_now_iso()),
            )

    def remove_blacklist(self, kind: str, value: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM blacklist WHERE kind = ? AND value = ?",
                (kind, value.strip()),
            )
            return cur.rowcount

    def list_blacklist(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if kind:
                rows = conn.execute(
                    "SELECT kind, value, reason, created_at FROM blacklist WHERE kind = ? ORDER BY created_at DESC",
                    (kind,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT kind, value, reason, created_at FROM blacklist ORDER BY created_at DESC"
                ).fetchall()
        return [dict(r) for r in rows]

    def is_blacklisted(
        self,
        *,
        item_id: str | None = None,
        seller_id: str | None = None,
        seller_nick: str | None = None,
    ) -> tuple[bool, str]:
        checks: list[tuple[str, str]] = []
        if item_id:
            checks.append(("item", str(item_id).strip()))
        if seller_id:
            checks.append(("seller", str(seller_id).strip()))
        if seller_nick:
            checks.append(("seller", str(seller_nick).strip()))
        if not checks:
            return False, ""

        with self._connect() as conn:
            for kind, val in checks:
                row = conn.execute(
                    "SELECT reason FROM blacklist WHERE kind = ? AND value = ?",
                    (kind, val),
                ).fetchone()
                if row is not None:
                    reason = row["reason"] or f"blacklisted_{kind}:{val}"
                    return True, reason
        return False, ""

    # --- FailureGuard Storage ---

    def get_guard_state(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM failure_guard WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_guard_states(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM failure_guard ORDER BY task_id ASC").fetchall()
        return [dict(r) for r in rows]

    def upsert_guard_state(self, state: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO failure_guard (
                    task_id, consecutive_failures, last_reason, last_failure_at,
                    paused_until, last_notified_date, state_fingerprint
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state["task_id"],
                    int(state.get("consecutive_failures", 0)),
                    str(state.get("last_reason", "")),
                    str(state.get("last_failure_at", "")),
                    str(state.get("paused_until", "")),
                    str(state.get("last_notified_date", "")),
                    str(state.get("state_fingerprint", "")),
                ),
            )

    def clear_guard_state(self, task_id: str | None = None) -> int:
        with self._connect() as conn:
            if task_id:
                cur = conn.execute("DELETE FROM failure_guard WHERE task_id = ?", (task_id,))
            else:
                cur = conn.execute("DELETE FROM failure_guard")
            return cur.rowcount

    def update_local_images(
        self,
        item_id: str,
        local_images: list[str],
        *,
        task_id: str | None = None,
    ) -> int:
        payload = json.dumps(list(local_images), ensure_ascii=False)
        with self._connect() as conn:
            if task_id:
                cur = conn.execute(
                    "UPDATE items SET local_images_json = ? WHERE item_id = ? AND task_id = ?",
                    (payload, str(item_id), str(task_id)),
                )
            else:
                cur = conn.execute(
                    "UPDATE items SET local_images_json = ? WHERE item_id = ?",
                    (payload, str(item_id)),
                )
            return cur.rowcount

    def update_ocr_summary(
        self,
        item_id: str,
        ocr_summary: dict[str, Any],
        *,
        task_id: str | None = None,
    ) -> int:
        payload = json.dumps(ocr_summary or {}, ensure_ascii=False)
        with self._connect() as conn:
            if task_id:
                cur = conn.execute(
                    "UPDATE items SET ocr_summary_json = ? WHERE item_id = ? AND task_id = ?",
                    (payload, str(item_id), str(task_id)),
                )
            else:
                cur = conn.execute(
                    "UPDATE items SET ocr_summary_json = ? WHERE item_id = ?",
                    (payload, str(item_id)),
                )
            return cur.rowcount

    def list_protected_image_paths(self) -> list[str]:
        """Return all local image paths belonging to active approved/notified/pending_review items."""
        paths: list[str] = []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT local_images_json FROM items
                WHERE status IN ('approved', 'notified', 'pending_review')
                  AND followup_status NOT IN ('expired', 'dismissed')
                  AND local_images_json IS NOT NULL
                  AND local_images_json != ''
                """
            ).fetchall()
        for row in rows:
            try:
                parsed = json.loads(row["local_images_json"] or "[]")
            except Exception:
                parsed = []
            if isinstance(parsed, list):
                for entry in parsed:
                    if isinstance(entry, str) and entry.strip():
                        paths.append(entry.strip())
        return paths

    def list_active_deals_for_availability_check(
        self,
        *,
        limit: int = 15,
        min_recheck_hours: float = 4.0,
        now_dt: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return active recommended items due for live sold/off-shelf verification, oldest-checked first."""
        ref = now_dt or datetime.now(timezone.utc).astimezone()
        cutoff = ref - timedelta(hours=max(0.0, float(min_recheck_hours)))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM items
                WHERE status IN ('notified', 'approved')
                  AND followup_status IN ('to_contact', 'chatted', 'bargaining')
                ORDER BY
                    CASE WHEN availability_checked_at = '' THEN 0 ELSE 1 END ASC,
                    availability_checked_at ASC,
                    last_seen_at DESC
                """
            ).fetchall()

        selected: list[dict[str, Any]] = []
        for row in rows:
            checked_raw = str(row["availability_checked_at"] or "").strip()
            if checked_raw and min_recheck_hours > 0:
                try:
                    checked_dt = datetime.fromisoformat(checked_raw)
                    if checked_dt.tzinfo is None:
                        checked_dt = checked_dt.replace(tzinfo=ref.tzinfo)
                    if checked_dt > cutoff:
                        continue
                except ValueError:
                    pass
            selected.append(_decode_item_row(row))
            if len(selected) >= max(1, int(limit)):
                break
        return selected

    def record_availability_check(
        self,
        item_id: str,
        *,
        available: bool,
        reason: str = "",
        task_id: str | None = None,
        checked_at: str | None = None,
    ) -> int:
        """Persist live availability verification timestamp and auto-expire sold items."""
        ts = checked_at or _utc_now_iso()
        with self._connect() as conn:
            if task_id:
                rows = conn.execute(
                    "SELECT task_id, detail_json FROM items WHERE item_id = ? AND task_id = ?",
                    (str(item_id), str(task_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT task_id, detail_json FROM items WHERE item_id = ?",
                    (str(item_id),),
                ).fetchall()

            updated = 0
            for row in rows:
                if available:
                    cur = conn.execute(
                        "UPDATE items SET availability_checked_at = ? WHERE item_id = ? AND task_id = ?",
                        (ts, str(item_id), row["task_id"]),
                    )
                else:
                    try:
                        detail = json.loads(row["detail_json"] or "{}")
                        if not isinstance(detail, dict):
                            detail = {}
                    except Exception:
                        detail = {}
                    detail["is_available"] = False
                    detail["unavailable_reason"] = str(reason or "sold_or_offshelf")
                    cur = conn.execute(
                        """
                        UPDATE items
                        SET followup_status = 'expired',
                            availability_checked_at = ?,
                            detail_json = ?
                        WHERE item_id = ? AND task_id = ?
                        """,
                        (ts, json.dumps(detail, ensure_ascii=False), str(item_id), row["task_id"]),
                    )
                updated += cur.rowcount
            return updated

    def get_maintenance_state(self, key: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM maintenance_state WHERE key = ?",
                (str(key),),
            ).fetchone()
        return str(row["value"]) if row else ""

    def set_maintenance_state(
        self,
        key: str,
        value: str,
        *,
        updated_at: str | None = None,
    ) -> None:
        ts = updated_at or _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO maintenance_state (key, value, updated_at)
                VALUES (?, ?, ?)
                """,
                (str(key), str(value), ts),
            )
