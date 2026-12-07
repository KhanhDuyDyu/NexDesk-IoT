"""UDP Auto-Discovery (for ESP32 zero-config LAN IP) & Direct USB Serial Bridge."""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import socket
import threading
import time
from typing import Any, Callable

from .config import PORT
from .hardware import get_lan_ip

DISCOVERY_UDP_PORT = 42100


class UdpDiscoveryServer:
    """Listens on UDP 42100 for 'NEXDESK_DISCOVER' and replies with current LAN IP & port."""

    def __init__(self, http_port: int = PORT, udp_port: int = DISCOVERY_UDP_PORT) -> None:
        self.http_port = http_port
        self.udp_port = udp_port
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self.last_request_from: str | None = None
        self.request_count: int = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="NexDesk-UDP-Discovery", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def _run(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self.udp_port))
            sock.settimeout(1.0)
            self._sock = sock
        except OSError:
            return

        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(256)
                msg = data.decode("ascii", errors="ignore").strip()
                if msg == "NEXDESK_DISCOVER":
                    lan_ip = get_lan_ip()
                    reply = f"NEXDESK_AGENT|{lan_ip}|{self.http_port}".encode("ascii")
                    sock.sendto(reply, addr)
                    self.last_request_from = addr[0]
                    self.request_count += 1
            except socket.timeout:
                continue
            except OSError:
                break
        try:
            sock.close()
        except Exception:
            pass


# --- Pure Win32 Serial Port (zero pyserial dependency) ---
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class DCB(ctypes.Structure):
    _fields_ = [
        ("DCBlength", wintypes.DWORD),
        ("BaudRate", wintypes.DWORD),
        ("fFlags", wintypes.DWORD),
        ("wReserved", wintypes.WORD),
        ("XonLim", wintypes.WORD),
        ("XoffLim", wintypes.WORD),
        ("ByteSize", wintypes.BYTE),
        ("Parity", wintypes.BYTE),
        ("StopBits", wintypes.BYTE),
        ("XonChar", ctypes.c_char),
        ("XoffChar", ctypes.c_char),
        ("ErrorChar", ctypes.c_char),
        ("EofChar", ctypes.c_char),
        ("EvtChar", ctypes.c_char),
        ("wReserved1", wintypes.WORD),
    ]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [
        ("ReadIntervalTimeout", wintypes.DWORD),
        ("ReadTotalTimeoutMultiplier", wintypes.DWORD),
        ("ReadTotalTimeoutConstant", wintypes.DWORD),
        ("WriteTotalTimeoutMultiplier", wintypes.DWORD),
        ("WriteTotalTimeoutConstant", wintypes.DWORD),
    ]


class UsbSerialBridge:
    """Optional direct USB COM bridge for offline / coffee-shop fallback."""

    def __init__(self, on_frame: Callable[[str], None] | None = None) -> None:
        self._on_frame = on_frame
        self._handle: int | None = None
        self._port: str | None = None
        self._baud: int = 115200
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last_error: str = ""

    @property
    def is_connected(self) -> bool:
        return self._handle is not None

    def get_status(self) -> dict[str, Any]:
        return {
            "connected": self.is_connected,
            "port": self._port,
            "baud": self._baud,
            "last_error": self.last_error,
        }

    def connect(self, port: str, baud: int = 115200) -> dict[str, Any]:
        self.disconnect()
        port_clean = port.strip().upper()
        if not port_clean.startswith("COM"):
            return {"ok": False, "detail": f"Tên cổng COM không hợp lệ: {port}"}

        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = ctypes.c_void_p
        dev_path = f"\\\\.\\{port_clean}"
        handle = k32.CreateFileW(
            dev_path, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None
        )
        if handle == INVALID_HANDLE_VALUE or not handle:
            self.last_error = f"Không mở được {port_clean} (có thể Arduino IDE / Serial Monitor đang giữ cổng)"
            return {"ok": False, "detail": self.last_error, **self.get_status()}

        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        k32.GetCommState(ctypes.c_void_p(handle), ctypes.byref(dcb))
        dcb.BaudRate = int(baud)
        dcb.ByteSize = 8
        dcb.Parity = 0
        dcb.StopBits = 0
        dcb.fFlags = 0x00000001  # fBinary = 1
        k32.SetCommState(ctypes.c_void_p(handle), ctypes.byref(dcb))

        timeouts = COMMTIMEOUTS(20, 0, 50, 0, 100)
        k32.SetCommTimeouts(ctypes.c_void_p(handle), ctypes.byref(timeouts))

        self._handle = handle
        self._port = port_clean
        self._baud = int(baud)
        self.last_error = ""
        self._stop.clear()
        self._thread = threading.Thread(target=self._reader_loop, name="NexDesk-USB-Serial", daemon=True)
        self._thread.start()
        return {"ok": True, "detail": f"Đã kết nối USB Serial {port_clean} @ {baud} bps", **self.get_status()}

    def disconnect(self) -> dict[str, Any]:
        self._stop.set()
        with self._lock:
            if self._handle is not None:
                try:
                    ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self._handle))
                except Exception:
                    pass
                self._handle = None
            old = self._port
            self._port = None
        return {"ok": True, "detail": f"Đã ngắt USB Serial ({old or 'none'})", **self.get_status()}

    def write_lines(self, lines: list[str]) -> bool:
        if not self._handle:
            return False
        payload = ("\n".join(lines) + "\n").encode("ascii", errors="ignore")
        written = wintypes.DWORD(0)
        with self._lock:
            if not self._handle:
                return False
            ok = ctypes.windll.kernel32.WriteFile(
                ctypes.c_void_p(self._handle),
                payload,
                len(payload),
                ctypes.byref(written),
                None,
            )
            return bool(ok)

    def _reader_loop(self) -> None:
        k32 = ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(256)
        nread = wintypes.DWORD(0)
        line_acc = ""
        while not self._stop.is_set() and self._handle is not None:
            try:
                ok = k32.ReadFile(
                    ctypes.c_void_p(self._handle), buf, 255, ctypes.byref(nread), None
                )
                if not ok:
                    time.sleep(0.1)
                    continue
                if nread.value > 0:
                    chunk = buf.raw[: nread.value].decode("ascii", errors="ignore")
                    line_acc += chunk
                    while "\n" in line_acc:
                        line, line_acc = line_acc.split("\n", 1)
                        line = line.strip()
                        if line.startswith("$") and self._on_frame:
                            self._on_frame(line)
            except Exception:
                time.sleep(0.1)
