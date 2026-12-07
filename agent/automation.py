"""Automation Rule Engine & Pomodoro Focus Manager."""
from __future__ import annotations

import time
from typing import Any, Callable

from .database import Database


class FocusManager:
    """Synchronized Pomodoro timer shared across Web App (Laptop/iPhone) and Dual-MCU."""

    def __init__(self, on_complete: Callable[[str], None] | None = None) -> None:
        self.work_minutes: int = 25
        self.break_minutes: int = 5
        self.phase: str = "work"  # "work" | "break"
        self.state: str = "idle"  # "idle" | "running" | "paused"
        self.remaining_sec: int = self.work_minutes * 60
        self.total_sec: int = self.work_minutes * 60
        self.completed_sessions: int = 0
        self._last_tick: float = time.monotonic()
        self._on_complete = on_complete

    def tick(self) -> bool:
        """Advance countdown. Returns True if phase just finished."""
        now = time.monotonic()
        dt = now - self._last_tick
        self._last_tick = now
        if self.state != "running":
            return False

        self.remaining_sec = max(0, int(round(self.remaining_sec - dt)))
        if self.remaining_sec <= 0:
            finished_phase = self.phase
            if finished_phase == "work":
                self.completed_sessions += 1
                self.phase = "break"
                self.total_sec = self.break_minutes * 60
            else:
                self.phase = "work"
                self.total_sec = self.work_minutes * 60
            self.remaining_sec = self.total_sec
            self.state = "paused"
            if self._on_complete:
                self._on_complete(finished_phase)
            return True
        return False

    def action(self, act: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = params or {}
        act = act.lower().strip()
        self._last_tick = time.monotonic()

        if act == "configure":
            self.work_minutes = max(1, min(120, int(params.get("work_minutes", self.work_minutes))))
            self.break_minutes = max(1, min(60, int(params.get("break_minutes", self.break_minutes))))
            self.phase = "work"
            self.state = "idle"
            self.total_sec = self.work_minutes * 60
            self.remaining_sec = self.total_sec
        elif act == "start":
            if self.remaining_sec <= 0:
                self.remaining_sec = self.total_sec
            self.state = "running"
        elif act == "pause":
            if self.state == "running":
                self.state = "paused"
        elif act == "toggle":
            if self.state == "running":
                self.state = "paused"
            else:
                if self.remaining_sec <= 0:
                    self.remaining_sec = self.total_sec
                self.state = "running"
        elif act == "reset":
            self.phase = "work"
            self.state = "idle"
            self.total_sec = self.work_minutes * 60
            self.remaining_sec = self.total_sec
        elif act == "adjust":
            delta_min = int(params.get("delta_minutes", 1))
            if self.state == "idle":
                self.work_minutes = max(1, min(120, self.work_minutes + delta_min))
                self.total_sec = self.work_minutes * 60
                self.remaining_sec = self.total_sec
            else:
                self.remaining_sec = max(60, min(7200, self.remaining_sec + delta_min * 60))
                self.total_sec = max(self.total_sec, self.remaining_sec)

        return self.to_dict()

    def to_dict(self) -> dict[str, Any]:
        progress = 0.0
        if self.total_sec > 0:
            progress = round(((self.total_sec - self.remaining_sec) / self.total_sec) * 100.0, 1)
        return {
            "state": self.state,
            "phase": self.phase,
            "work_minutes": self.work_minutes,
            "break_minutes": self.break_minutes,
            "remaining_sec": self.remaining_sec,
            "total_sec": self.total_sec,
            "progress_percent": progress,
            "completed_sessions": self.completed_sessions,
        }


class AutomationEngine:
    """Evaluates Condition -> Action -> Alert rules with anti-spam cooldown."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._last_triggered: dict[int, float] = {}

    def _extract_metric(self, telemetry: dict[str, Any], metric: str) -> float | None:
        if metric == "cpu_percent":
            return telemetry.get("cpu", {}).get("percent")
        if metric == "ram_percent":
            return telemetry.get("ram", {}).get("percent")
        if metric == "gpu_temp":
            return (telemetry.get("gpu") or {}).get("temp_c")
        if metric == "gpu_util":
            return (telemetry.get("gpu") or {}).get("util_percent")
        if metric == "battery_percent":
            return (telemetry.get("battery") or {}).get("percent")
        if metric == "disk_c_free_gb":
            return telemetry.get("disk_c_free_gb")
        return None

    def _match_operator(self, value: float, op: str, threshold: float) -> bool:
        if op == ">=":
            return value >= threshold
        if op == ">":
            return value > threshold
        if op == "<=":
            return value <= threshold
        if op == "<":
            return value < threshold
        if op == "==":
            return abs(value - threshold) < 1e-6
        return False

    def _match_extra(self, telemetry: dict[str, Any], extra: str) -> bool:
        if not extra:
            return True
        bat = telemetry.get("battery") or {}
        if extra == "charging":
            return bool(bat.get("ac_plugged"))
        if extra == "not_charging":
            return bool(bat.get("available")) and not bool(bat.get("ac_plugged"))
        return True

    def evaluate(self, telemetry: dict[str, Any]) -> list[dict[str, Any]]:
        """Return list of newly triggered rules (respecting cooldown)."""
        now = time.time()
        triggered: list[dict[str, Any]] = []
        for rule in self.db.get_rules():
            if not rule.get("enabled"):
                continue
            rule_id = int(rule["id"])
            cooldown = int(rule.get("cooldown_sec", 180))
            if now - self._last_triggered.get(rule_id, 0.0) < cooldown:
                continue

            val = self._extract_metric(telemetry, rule["metric"])
            if val is None:
                continue
            if not self._match_extra(telemetry, rule.get("extra_condition", "")):
                continue
            if self._match_operator(float(val), rule["operator"], float(rule["threshold"])):
                self._last_triggered[rule_id] = now
                triggered.append({**rule, "observed_value": val})
        return triggered
