"""SQLite persistence layer for NexDesk IoT."""
from __future__ import annotations

from contextlib import contextmanager
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterator

from .config import DB_PATH, DEFAULT_AUTOMATION_RULES, DEFAULT_BUTTONS


class Database:
    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_defaults()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS telemetry_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    cpu_percent REAL,
                    ram_percent REAL,
                    gpu_temp REAL,
                    gpu_util REAL,
                    battery_percent REAL,
                    net_down_kbps REAL,
                    net_up_kbps REAL
                );

                CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry_history(ts);

                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    severity TEXT NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'system',
                    is_read INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS automation_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    threshold REAL NOT NULL,
                    extra_condition TEXT NOT NULL DEFAULT '',
                    severity TEXT NOT NULL DEFAULT 'warning',
                    led_color TEXT NOT NULL DEFAULT '#EAB308',
                    led_mode TEXT NOT NULL DEFAULT 'blink',
                    dfplayer_track INTEGER,
                    message TEXT NOT NULL,
                    cooldown_sec INTEGER NOT NULL DEFAULT 180,
                    enabled INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS command_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    source TEXT NOT NULL,
                    command TEXT NOT NULL,
                    params TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    def _seed_defaults(self) -> None:
        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM automation_rules").fetchone()[0]
            if count == 0:
                for r in DEFAULT_AUTOMATION_RULES:
                    conn.execute(
                        """
                        INSERT INTO automation_rules
                        (name, metric, operator, threshold, extra_condition, severity,
                         led_color, led_mode, dfplayer_track, message, cooldown_sec, enabled)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            r["name"],
                            r["metric"],
                            r["operator"],
                            r["threshold"],
                            r["extra_condition"],
                            r["severity"],
                            r["led_color"],
                            r["led_mode"],
                            r["dfplayer_track"],
                            r["message"],
                            r["cooldown_sec"],
                            r["enabled"],
                        ),
                    )

            has_btn = conn.execute(
                "SELECT 1 FROM settings WHERE key = 'mcu_buttons'"
            ).fetchone()
            if not has_btn:
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    ("mcu_buttons", json.dumps(DEFAULT_BUTTONS, ensure_ascii=False)),
                )

    # --- Telemetry ---
    def insert_telemetry(self, t: dict[str, Any]) -> None:
        gpu = t.get("gpu") or {}
        bat = t.get("battery") or {}
        net = t.get("network") or {}
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_history
                (ts, cpu_percent, ram_percent, gpu_temp, gpu_util, battery_percent, net_down_kbps, net_up_kbps)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    t.get("timestamp", time.time()),
                    t.get("cpu", {}).get("percent"),
                    t.get("ram", {}).get("percent"),
                    gpu.get("temp_c"),
                    gpu.get("util_percent"),
                    bat.get("percent"),
                    net.get("down_kbps"),
                    net.get("up_kbps"),
                ),
            )
            # Giữ tối đa 2000 bản ghi gần nhất để DB luôn nhỏ gọn
            conn.execute(
                """
                DELETE FROM telemetry_history
                WHERE id NOT IN (
                    SELECT id FROM telemetry_history ORDER BY id DESC LIMIT 2000
                )
                """
            )

    def get_telemetry_history(self, limit: int = 60) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM telemetry_history ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # --- Alerts ---
    def add_alert(
        self, severity: str, title: str, message: str, source: str = "system"
    ) -> dict[str, Any]:
        ts = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO alerts (ts, severity, title, message, source, is_read)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (ts, severity, title, message, source),
            )
            alert_id = cur.lastrowid
        return {
            "id": alert_id,
            "ts": ts,
            "severity": severity,
            "title": title,
            "message": message,
            "source": source,
            "is_read": 0,
        }

    def get_alerts(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def count_unread_alerts(self) -> int:
        with self._connect() as conn:
            return int(
                conn.execute("SELECT COUNT(*) FROM alerts WHERE is_read = 0").fetchone()[0]
            )

    def mark_alerts_read(self) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE alerts SET is_read = 1 WHERE is_read = 0")

    def clear_alerts(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM alerts")

    # --- Automation Rules ---
    def get_rules(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM automation_rules ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]

    def get_rule(self, rule_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM automation_rules WHERE id = ?", (rule_id,)
            ).fetchone()
        return dict(row) if row else None

    def create_rule(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO automation_rules
                (name, metric, operator, threshold, extra_condition, severity,
                 led_color, led_mode, dfplayer_track, message, cooldown_sec, enabled)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(data["name"]).strip(),
                    str(data["metric"]),
                    str(data["operator"]),
                    float(data["threshold"]),
                    str(data.get("extra_condition", "")),
                    str(data.get("severity", "warning")),
                    str(data.get("led_color", "#EAB308")),
                    str(data.get("led_mode", "blink")),
                    data.get("dfplayer_track"),
                    str(data.get("message", data["name"])),
                    int(data.get("cooldown_sec", 180)),
                    1 if data.get("enabled", True) else 0,
                ),
            )
            rule_id = cur.lastrowid
        return self.get_rule(int(rule_id))  # type: ignore[return-value]

    def update_rule(self, rule_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_rule(rule_id)
        if not existing:
            return None
        allowed = {
            "name",
            "metric",
            "operator",
            "threshold",
            "extra_condition",
            "severity",
            "led_color",
            "led_mode",
            "dfplayer_track",
            "message",
            "cooldown_sec",
            "enabled",
        }
        updates = {}
        for k, v in patch.items():
            if k in allowed:
                if k == "enabled":
                    updates[k] = 1 if v else 0
                elif k == "threshold":
                    updates[k] = float(v)
                elif k == "cooldown_sec":
                    updates[k] = int(v)
                else:
                    updates[k] = v
        if not updates:
            return existing
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [rule_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE automation_rules SET {cols} WHERE id = ?", vals)
        return self.get_rule(rule_id)

    def delete_rule(self, rule_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM automation_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

    # --- Command Logs ---
    def log_command(
        self, source: str, command: str, params: dict[str, Any], status: str, detail: str = ""
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO command_logs (ts, source, command, params, status, detail)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (time.time(), source, command, json.dumps(params, ensure_ascii=False), status, detail),
            )
            conn.execute(
                """
                DELETE FROM command_logs
                WHERE id NOT IN (SELECT id FROM command_logs ORDER BY id DESC LIMIT 500)
                """
            )

    def get_command_logs(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM command_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            try:
                item["params"] = json.loads(item["params"])
            except Exception:
                item["params"] = {}
            result.append(item)
        return result

    # --- Key-Value Settings ---
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )
