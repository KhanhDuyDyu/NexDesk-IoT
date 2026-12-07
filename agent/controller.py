"""Windows Remote Control, Touchpad, Presentation & Screenshot Executor."""
from __future__ import annotations

import ctypes
from pathlib import Path
import subprocess
import time
from typing import Any

from .database import Database
from .fileshare import SHARED_DIR, write_windows_clipboard

VK_RETURN = 0x0D
VK_CONTROL = 0x11
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_V = 0x56
VK_F5 = 0x74
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_KEYUP = 0x0002

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800

SAFE_APP_COMMANDS: dict[str, list[str]] = {
    "vscode": ["cmd", "/c", "start", "", "code"],
    "explorer": ["explorer.exe"],
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "terminal": ["cmd", "/c", "start", "powershell"],
    "arduino": [
        "powershell",
        "-NoProfile",
        "-Command",
        "$p = @('C:\\Users\\admin\\AppData\\Local\\Programs\\Arduino IDE\\Arduino IDE.exe','C:\\Program Files\\Arduino IDE\\Arduino IDE.exe') | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($p) { Start-Process $p } else { Start-Process 'arduino-ide' }",
    ],
    "stm32cubeide": [
        "powershell",
        "-NoProfile",
        "-Command",
        "$p = Get-ChildItem 'C:\\ST' -Recurse -Filter 'stm32cubeide.exe' -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName; if ($p) { Start-Process $p }",
    ],
}

SLIDE_KEYS: dict[str, tuple[int, str]] = {
    "slide_start": (VK_F5, "Bắt đầu trình chiếu (F5)"),
    "slide_next": (VK_RIGHT, "Slide tiếp theo (→)"),
    "slide_prev": (VK_LEFT, "Slide trước (←)"),
    "slide_exit": (VK_ESCAPE, "Thoát trình chiếu (Esc)"),
    "key_enter": (VK_RETURN, "Nhấn Enter"),
    "key_space": (VK_SPACE, "Nhấn Space"),
    "key_esc": (VK_ESCAPE, "Nhấn Esc"),
}


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _press_vk(vk_code: int, repeat: int = 1) -> None:
    user32 = ctypes.windll.user32
    for _ in range(max(1, repeat)):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)


def _send_ctrl_v() -> None:
    user32 = ctypes.windll.user32
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_V, 0, 0, 0)
    user32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)


class SystemController:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.scheduled_shutdown_at: float | None = None

    def get_state(self) -> dict[str, Any]:
        remaining = None
        if self.scheduled_shutdown_at is not None:
            rem = int(self.scheduled_shutdown_at - time.time())
            if rem <= 0:
                self.scheduled_shutdown_at = None
            else:
                remaining = rem
        return {"scheduled_shutdown_sec": remaining}

    def execute(
        self, command: str, params: dict[str, Any] | None = None, source: str = "web"
    ) -> dict[str, Any]:
        params = params or {}
        cmd = command.strip().lower()
        try:
            detail = self._dispatch(cmd, params)
            # Don't flood audit log with high-frequency mouse moves
            if cmd != "mouse_move":
                self.db.log_command(source, cmd, params, "ok", detail)
            return {"ok": True, "command": cmd, "detail": detail, **self.get_state()}
        except Exception as exc:
            detail = str(exc)
            self.db.log_command(source, cmd, params, "error", detail)
            return {"ok": False, "command": cmd, "detail": detail, **self.get_state()}

    def _capture_screenshot(self) -> str:
        SHARED_DIR.mkdir(parents=True, exist_ok=True)
        fname = f"screenshot_{time.strftime('%Y%m%d_%H%M%S')}.png"
        out_path = SHARED_DIR / fname
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
            "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
            "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
            "$g = [System.Drawing.Graphics]::FromImage($bmp); "
            "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
            f"$bmp.Save('{str(out_path)}', [System.Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose(); $bmp.Dispose()"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=6.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not out_path.exists():
            raise RuntimeError("Không thể chụp ảnh màn hình")
        return f"Đã chụp màn hình và lưu vào shared_files/{fname}"

    def _dispatch(self, cmd: str, params: dict[str, Any]) -> str:
        user32 = ctypes.windll.user32

        if cmd == "volume_up":
            steps = min(10, max(1, int(params.get("steps", 2))))
            _press_vk(VK_VOLUME_UP, steps)
            return f"Đã tăng âm lượng (+{steps * 2}%)"

        if cmd == "volume_down":
            steps = min(10, max(1, int(params.get("steps", 2))))
            _press_vk(VK_VOLUME_DOWN, steps)
            return f"Đã giảm âm lượng (-{steps * 2}%)"

        if cmd == "volume_mute":
            _press_vk(VK_VOLUME_MUTE, 1)
            return "Đã bật/tắt tiếng hệ thống"

        if cmd == "media_play_pause":
            _press_vk(VK_MEDIA_PLAY_PAUSE, 1)
            return "Đã phát / tạm dừng media"

        if cmd == "media_next":
            _press_vk(VK_MEDIA_NEXT_TRACK, 1)
            return "Đã chuyển bài tiếp theo"

        if cmd == "media_prev":
            _press_vk(VK_MEDIA_PREV_TRACK, 1)
            return "Đã quay lại bài trước"

        if cmd in SLIDE_KEYS:
            vk, label = SLIDE_KEYS[cmd]
            _press_vk(vk, 1)
            return label

        if cmd == "mouse_move":
            dx = int(round(float(params.get("dx", 0))))
            dy = int(round(float(params.get("dy", 0))))
            pt = POINT()
            if user32.GetCursorPos(ctypes.byref(pt)):
                user32.SetCursorPos(pt.x + dx, pt.y + dy)
            else:
                user32.mouse_event(MOUSEEVENTF_MOVE, dx, dy, 0, 0)
            return f"Di chuyển chuột ({dx}, {dy})"

        if cmd == "mouse_click":
            btn = str(params.get("button", "left")).lower()
            if btn == "right":
                user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
                user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
                return "Click chuột phải"
            if btn == "double":
                for _ in range(2):
                    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                return "Double click chuột trái"
            user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            return "Click chuột trái"

        if cmd == "mouse_scroll":
            delta = max(-600, min(600, int(params.get("delta", -120))))
            user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
            return f"Cuộn trang ({delta})"

        if cmd == "type_text":
            text = str(params.get("text", ""))
            if not text:
                raise ValueError("Nội dung văn bản trống")
            write_windows_clipboard(text)
            time.sleep(0.05)
            _send_ctrl_v()
            if params.get("enter"):
                time.sleep(0.03)
                _press_vk(VK_RETURN, 1)
            return f"Đã nhập văn bản ({len(text)} ký tự)"

        if cmd == "screenshot":
            return self._capture_screenshot()

        if cmd == "lock":
            user32.LockWorkStation()
            return "Đã khóa màn hình Windows"

        if cmd == "sleep":
            subprocess.Popen(
                ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return "Đã gửi lệnh đưa laptop vào chế độ Sleep"

        if cmd == "shutdown":
            delay_min = max(1, min(240, int(params.get("minutes", 5))))
            delay_sec = delay_min * 60
            subprocess.run(
                ["shutdown", "/s", "/t", str(delay_sec)],
                check=False,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.scheduled_shutdown_at = time.time() + delay_sec
            return f"Đã hẹn giờ tắt máy sau {delay_min} phút"

        if cmd == "cancel_shutdown":
            subprocess.run(
                ["shutdown", "/a"],
                check=False,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.scheduled_shutdown_at = None
            return "Đã hủy lịch hẹn giờ tắt máy"

        if cmd == "launch_app":
            app_key = str(params.get("app", "")).lower().strip()
            if app_key not in SAFE_APP_COMMANDS:
                raise ValueError(f"Ứng dụng '{app_key}' chưa nằm trong danh sách cho phép")
            subprocess.Popen(
                SAFE_APP_COMMANDS[app_key],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return f"Đã mở ứng dụng: {app_key}"

        raise ValueError(f"Lệnh không được hỗ trợ: {cmd}")
