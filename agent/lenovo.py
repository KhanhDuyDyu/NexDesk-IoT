"""Lenovo LOQ Thermal, Fan, CPU Temp & Keyboard Backlight Controller.

Supports 2 automatic layers (no Conservation Mode):
1. Hardware Layer (Admin): root\\WMI\\LENOVO_GAMEZONE_DATA
   - GetSmartFanMode / SetSmartFanMode (1 = Quiet, 2 = Auto, 3 = Performance)
   - GetCPUTemp (real CPU package temperature in °C)
   - GetFan1Speed / GetFan2Speed (fan RPM)
   - GetKeyboardLight / SetKeyboardLight (0 = Off, 1 = Low, 2 = High)
2. Fallback Layer (Standard user): Windows 11 Power Overlay API (powrprof.dll)
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import time
import uuid
from typing import Any

from .database import Database

LENOVO_MODES: dict[str, dict[str, Any]] = {
    "quiet": {
        "id": "quiet",
        "name": "Im lặng",
        "en_name": "Quiet",
        "icon": "🍃",
        "wmi_id": 1,
        "overlay_guid": "961cc777-2547-4f9d-8174-7d86181b8a7a",
        "color": "#3B82F6",
        "description": "Giảm quạt và điện năng, êm ái và mát mẻ khi học tập",
    },
    "auto": {
        "id": "auto",
        "name": "Tự động",
        "en_name": "Auto / Balanced",
        "icon": "⚖️",
        "wmi_id": 2,
        "overlay_guid": "00000000-0000-0000-0000-000000000000",
        "color": "#38BDF8",
        "description": "Tự cân bằng thông minh giữa hiệu năng và độ ồn",
    },
    "performance": {
        "id": "performance",
        "name": "Hiệu năng",
        "en_name": "Performance",
        "icon": "🚀",
        "wmi_id": 3,
        "overlay_guid": "ded574b5-45a0-4f42-8737-46345c09c238",
        "color": "#EF4444",
        "description": "Đẩy tối đa công suất CPU/GPU và tản nhiệt (khuyên cắm sạc)",
    },
}

_WMI_TO_MODE = {1: "quiet", 2: "auto", 3: "performance"}
_OVERLAY_TO_MODE = {
    "961cc777-2547-4f9d-8174-7d86181b8a7a": "quiet",
    "00000000-0000-0000-0000-000000000000": "auto",
    "381b4222-f694-41f0-9685-ff5bb260df2e": "auto",
    "ded574b5-45a0-4f42-8737-46345c09c238": "performance",
}
_CYCLE_ORDER = ["quiet", "auto", "performance"]


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _guid_to_ctypes(guid_str: str):
    raw = uuid.UUID(guid_str).bytes_le
    return (ctypes.c_ubyte * 16).from_buffer_copy(raw)


def _get_windows_overlay_mode() -> str:
    try:
        buf = (ctypes.c_ubyte * 16)()
        ret = ctypes.windll.powrprof.PowerGetEffectiveOverlayScheme(ctypes.byref(buf))
        if ret == 0:
            guid_str = str(uuid.UUID(bytes_le=bytes(buf))).lower()
            return _OVERLAY_TO_MODE.get(guid_str, "auto")
    except Exception:
        pass
    return "auto"


def _set_windows_overlay_mode(mode_id: str) -> bool:
    try:
        guid_str = LENOVO_MODES[mode_id]["overlay_guid"]
        g_buf = _guid_to_ctypes(guid_str)
        ret = ctypes.windll.powrprof.PowerSetActiveOverlayScheme(ctypes.byref(g_buf))
        return ret == 0
    except Exception:
        return False


def _query_lenovo_wmi_bundle() -> dict[str, Any] | None:
    """Read mode, CPU temp, fan1/fan2 RPM, and keyboard light in ONE PowerShell call."""
    ps = (
        "$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop; "
        "$out = @{}; "
        "try { $out.mode = ($gz | Invoke-CimMethod -MethodName GetSmartFanMode).Data } catch {}; "
        "try { $out.cpu_temp = ($gz | Invoke-CimMethod -MethodName GetCPUTemp).Data } catch {}; "
        "try { $out.fan1 = ($gz | Invoke-CimMethod -MethodName GetFan1Speed).Data } catch {}; "
        "try { $out.fan2 = ($gz | Invoke-CimMethod -MethodName GetFan2Speed).Data } catch {}; "
        "try { $out.kbd_light = ($gz | Invoke-CimMethod -MethodName GetKeyboardLight).Data } catch {}; "
        "$out | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=3.5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            return json.loads(proc.stdout.strip())
    except Exception:
        pass
    return None


def _set_lenovo_wmi_mode(wmi_id: int) -> bool:
    try:
        ps = (
            "$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop; "
            f"$null = $gz | Invoke-CimMethod -MethodName SetSmartFanMode -Arguments @{{Data=[uint32]{int(wmi_id)}}}; "
            "Write-Output OK"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=3.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0 and "OK" in proc.stdout
    except Exception:
        return False


def _set_lenovo_keyboard_light(level: int) -> bool:
    try:
        ps = (
            "$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop; "
            f"$null = $gz | Invoke-CimMethod -MethodName SetKeyboardLight -Arguments @{{Data=[uint32]{int(level)}}}; "
            "Write-Output OK"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=3.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0 and "OK" in proc.stdout
    except Exception:
        return False


def _clean_temp(val: Any) -> float | None:
    try:
        t = float(val)
        if 15.0 <= t <= 115.0:
            return round(t, 1)
    except (TypeError, ValueError):
        pass
    return None


def _clean_rpm(val: Any) -> int | None:
    try:
        rpm = int(val)
        if 0 <= rpm <= 12000:
            return rpm
    except (TypeError, ValueError):
        pass
    return None


class LenovoController:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.admin: bool = is_admin()
        self.backend: str = "windows_power"  # "lenovo_wmi" | "windows_power"
        self.current_mode: str = "auto"
        self.cpu_temp_c: float | None = None
        self.fan1_rpm: int | None = None
        self.fan2_rpm: int | None = None
        self.keyboard_light: int | None = None
        self._last_refresh: float = 0.0
        self.refresh(force=True)

    def refresh(self, force: bool = False) -> dict[str, Any]:
        now = time.time()
        if not force and (now - self._last_refresh) < 5.0:
            return self.get_state()
        self._last_refresh = now

        if self.admin:
            bundle = _query_lenovo_wmi_bundle()
            if bundle:
                self.backend = "lenovo_wmi"
                mode_val = bundle.get("mode")
                if mode_val in _WMI_TO_MODE:
                    self.current_mode = _WMI_TO_MODE[int(mode_val)]
                self.cpu_temp_c = _clean_temp(bundle.get("cpu_temp"))
                self.fan1_rpm = _clean_rpm(bundle.get("fan1"))
                self.fan2_rpm = _clean_rpm(bundle.get("fan2"))
                kbd = bundle.get("kbd_light")
                if isinstance(kbd, int) and 0 <= kbd <= 2:
                    self.keyboard_light = kbd
                return self.get_state()

        self.backend = "windows_power"
        self.current_mode = _get_windows_overlay_mode()
        return self.get_state()

    def set_mode(self, mode_id: str, source: str = "web") -> dict[str, Any]:
        mid = mode_id.strip().lower()
        if mid not in LENOVO_MODES:
            return {"ok": False, "detail": f"Chế độ Lenovo không hợp lệ: {mode_id}"}

        cfg = LENOVO_MODES[mid]
        wmi_ok = False
        if self.admin:
            wmi_ok = _set_lenovo_wmi_mode(cfg["wmi_id"])

        win_ok = _set_windows_overlay_mode(mid)

        if wmi_ok:
            self.backend = "lenovo_wmi"
            self.current_mode = mid
            detail = f"Đã chuyển Lenovo LOQ sang chế độ {cfg['name']} ({cfg['en_name']}) qua Lenovo WMI"
            self.db.log_command(source, "lenovo_mode", {"mode": mid, "backend": "lenovo_wmi"}, "ok", detail)
            return {"ok": True, "detail": detail, "lenovo": self.get_state()}

        if win_ok:
            self.backend = "windows_power"
            self.current_mode = mid
            detail = f"Đã chuyển sang chế độ {cfg['name']} ({cfg['en_name']}) qua Windows Power Mode"
            self.db.log_command(source, "lenovo_mode", {"mode": mid, "backend": "windows_power"}, "ok", detail)
            return {"ok": True, "detail": detail, "lenovo": self.get_state()}

        detail = "Không thể đổi chế độ hiệu năng (hãy thử chạy bằng quyền Administrator)"
        self.db.log_command(source, "lenovo_mode", {"mode": mid}, "error", detail)
        return {"ok": False, "detail": detail, "lenovo": self.get_state()}

    def cycle_mode(self, source: str = "mcu_button") -> dict[str, Any]:
        idx = _CYCLE_ORDER.index(self.current_mode) if self.current_mode in _CYCLE_ORDER else 0
        nxt = _CYCLE_ORDER[(idx + 1) % len(_CYCLE_ORDER)]
        return self.set_mode(nxt, source=source)

    def set_keyboard_light(self, level: int, source: str = "web") -> dict[str, Any]:
        lvl = max(0, min(2, int(level)))
        if not self.admin:
            detail = "Cần chạy Agent quyền Administrator để chỉnh đèn nền bàn phím Lenovo"
            return {"ok": False, "detail": detail, "lenovo": self.get_state()}
        ok = _set_lenovo_keyboard_light(lvl)
        if ok:
            self.keyboard_light = lvl
            names = {0: "Tắt", 1: "Sáng nhẹ", 2: "Sáng mạnh"}
            detail = f"Đèn nền bàn phím Lenovo: {names.get(lvl, str(lvl))}"
            self.db.log_command(source, "lenovo_keyboard", {"level": lvl}, "ok", detail)
            return {"ok": True, "detail": detail, "lenovo": self.get_state()}
        return {
            "ok": False,
            "detail": "Máy hoặc firmware hiện tại không hỗ trợ chỉnh đèn phím qua WMI",
            "lenovo": self.get_state(),
        }

    def get_state(self) -> dict[str, Any]:
        return {
            "current": self.current_mode,
            "backend": self.backend,
            "is_admin": self.admin,
            "backend_label": (
                "Lenovo WMI Phần cứng (Admin)"
                if self.backend == "lenovo_wmi"
                else "Windows Power Mode (Chạy Admin để chỉnh quạt & đèn phím)"
            ),
            "cpu_temp_c": self.cpu_temp_c,
            "fan1_rpm": self.fan1_rpm,
            "fan2_rpm": self.fan2_rpm,
            "keyboard_light": self.keyboard_light,
            "modes": list(LENOVO_MODES.values()),
        }
