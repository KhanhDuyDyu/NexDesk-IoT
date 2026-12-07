"""LAN File Transfer & Real Windows Clipboard Sync (iPhone <-> Laptop)."""
from __future__ import annotations

import ctypes
from pathlib import Path
import re
import time
from typing import Any

from .config import ROOT_DIR

SHARED_DIR = ROOT_DIR / "shared_files"
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def _sanitize_filename(name: str) -> str:
    base = Path(name).name.strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)
    return base or f"file_{int(time.time())}.bin"


def read_windows_clipboard() -> str:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(0):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        user32.CloseClipboard()


def write_windows_clipboard(text: str) -> bool:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    encoded = text.encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(0):
        return False
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        ctypes.memmove(ptr, encoded, len(encoded))
        kernel32.GlobalUnlock(hmem)
        user32.SetClipboardData(CF_UNICODETEXT, hmem)
        return True
    except Exception:
        return False
    finally:
        user32.CloseClipboard()


class FileShareManager:
    def __init__(self, base_dir: Path | str = SHARED_DIR) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.clip_history: list[dict[str, Any]] = []

    def list_files(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for p in self.base_dir.iterdir():
            if not p.is_file():
                continue
            st = p.stat()
            items.append(
                {
                    "name": p.name,
                    "size_bytes": st.st_size,
                    "modified_at": st.st_mtime,
                }
            )
        items.sort(key=lambda x: x["modified_at"], reverse=True)
        return items

    def resolve_safe_path(self, name: str) -> Path | None:
        safe_name = Path(name).name
        if not safe_name or safe_name in (".", ".."):
            return None
        target = (self.base_dir / safe_name).resolve()
        try:
            target.relative_to(self.base_dir.resolve())
        except ValueError:
            return None
        return target

    def save_bytes(self, original_name: str, data: bytes) -> dict[str, Any]:
        safe = _sanitize_filename(original_name)
        target = self.base_dir / safe
        if target.exists():
            stem, suf = target.stem, target.suffix
            target = self.base_dir / f"{stem}_{int(time.time())}{suf}"
        target.write_bytes(data)
        st = target.stat()
        return {"name": target.name, "size_bytes": st.st_size, "modified_at": st.st_mtime}

    def delete_file(self, name: str) -> bool:
        target = self.resolve_safe_path(name)
        if not target or not target.is_file():
            return False
        target.unlink()
        return True

    def get_clipboard(self) -> dict[str, Any]:
        current = read_windows_clipboard()
        return {"text": current, "history": self.clip_history[:10]}

    def set_clipboard(self, text: str, source: str = "iphone") -> dict[str, Any]:
        ok = write_windows_clipboard(text)
        if text.strip():
            self.clip_history.insert(
                0,
                {"text": text[:2000], "source": source, "ts": time.time()},
            )
            self.clip_history = self.clip_history[:10]
        return {"ok": ok, "text": text, "history": self.clip_history}
