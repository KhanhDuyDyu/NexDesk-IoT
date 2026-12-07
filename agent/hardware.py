"""Windows Hardware Scanner & Real-time Telemetry Collector.

Works out-of-the-box on Windows 11 using Win32 APIs (ctypes), Windows Registry,
and nvidia-smi — with automatic upgrade to psutil/pyserial if installed.
"""
from __future__ import annotations

import csv
import ctypes
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import time
from ctypes import wintypes
from typing import Any

try:
    import winreg
except ImportError:
    winreg = None  # type: ignore[assignment]

try:
    import psutil  # type: ignore[import-not-found]
except ImportError:
    psutil = None

try:
    from serial.tools import list_ports  # type: ignore[import-not-found]
except ImportError:
    list_ports = None


# --- Win32 Structures ---
class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


class MIB_IFROW(ctypes.Structure):
    _fields_ = [
        ("wszName", wintypes.WCHAR * 256),
        ("dwIndex", wintypes.DWORD),
        ("dwType", wintypes.DWORD),
        ("dwMtu", wintypes.DWORD),
        ("dwSpeed", wintypes.DWORD),
        ("dwPhysAddrLen", wintypes.DWORD),
        ("bPhysAddr", ctypes.c_ubyte * 8),
        ("dwAdminStatus", wintypes.DWORD),
        ("dwOperStatus", wintypes.DWORD),
        ("dwLastChange", wintypes.DWORD),
        ("dwInOctets", wintypes.DWORD),
        ("dwInUcastPkts", wintypes.DWORD),
        ("dwInNUcastPkts", wintypes.DWORD),
        ("dwInDiscards", wintypes.DWORD),
        ("dwInErrors", wintypes.DWORD),
        ("dwInUnknownProtos", wintypes.DWORD),
        ("dwOutOctets", wintypes.DWORD),
        ("dwOutUcastPkts", wintypes.DWORD),
        ("dwOutNUcastPkts", wintypes.DWORD),
        ("dwOutDiscards", wintypes.DWORD),
        ("dwOutErrors", wintypes.DWORD),
        ("dwOutQLen", wintypes.DWORD),
        ("dwDescrLen", wintypes.DWORD),
        ("bDescr", ctypes.c_char * 256),
    ]


def _filetime_to_int(ft: FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _read_reg_str(root: int, subkey: str, value_name: str) -> str | None:
    if not winreg:
        return None
    try:
        with winreg.OpenKey(root, subkey) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return str(val).strip()
    except OSError:
        return None


def _read_reg_int(root: int, subkey: str, value_name: str) -> int | None:
    if not winreg:
        return None
    try:
        with winreg.OpenKey(root, subkey) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return int(val)
    except (OSError, ValueError, TypeError):
        return None


def get_lan_ip() -> str:
    """Detect primary LAN IPv4 address for iPhone PWA access."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.5)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


class HardwareMonitor:
    def __init__(self) -> None:
        self._prev_cpu_times: tuple[int, int, int] | None = None
        self._prev_net_bytes: tuple[int, int, float] | None = None
        self._known_com_ports: set[str] = set()
        self._hardware_profile: dict[str, Any] | None = None
        self._battery_health: dict[str, Any] | None = None
        self._battery_health_ts: float = 0.0
        # Prime CPU & network baselines
        self._read_cpu_percent()
        self._read_network_speed()

    # --- CPU ---
    def _read_cpu_percent(self) -> float:
        if psutil is not None:
            return round(float(psutil.cpu_percent(interval=None)), 1)

        idle = FILETIME()
        kernel = FILETIME()
        user = FILETIME()
        ok = ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        )
        if not ok:
            return 0.0
        cur = (_filetime_to_int(idle), _filetime_to_int(kernel), _filetime_to_int(user))
        if self._prev_cpu_times is None:
            self._prev_cpu_times = cur
            return 0.0
        p_idle, p_kernel, p_user = self._prev_cpu_times
        self._prev_cpu_times = cur

        d_idle = cur[0] - p_idle
        d_kernel = cur[1] - p_kernel
        d_user = cur[2] - p_user
        total = d_kernel + d_user
        if total <= 0:
            return 0.0
        busy = max(0, total - d_idle)
        return round(min(100.0, (busy / total) * 100.0), 1)

    # --- RAM ---
    def _read_ram(self) -> dict[str, Any]:
        if psutil is not None:
            vm = psutil.virtual_memory()
            return {
                "total_gb": round(vm.total / (1024**3), 2),
                "used_gb": round(vm.used / (1024**3), 2),
                "available_gb": round(vm.available / (1024**3), 2),
                "percent": round(float(vm.percent), 1),
            }

        mem = MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
        total_gb = mem.ullTotalPhys / (1024**3)
        avail_gb = mem.ullAvailPhys / (1024**3)
        used_gb = max(0.0, total_gb - avail_gb)
        return {
            "total_gb": round(total_gb, 2),
            "used_gb": round(used_gb, 2),
            "available_gb": round(avail_gb, 2),
            "percent": round(float(mem.dwMemoryLoad), 1),
        }

    # --- GPU (NVIDIA via nvidia-smi) ---
    def _read_gpu(self) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,clocks.gr",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2.5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                line = proc.stdout.strip().splitlines()[0]
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 7:
                    def _f(v: str) -> float | None:
                        try:
                            return round(float(v), 1)
                        except ValueError:
                            return None

                    return {
                        "available": True,
                        "name": parts[0],
                        "temp_c": _f(parts[1]),
                        "util_percent": _f(parts[2]),
                        "vram_used_mb": _f(parts[3]),
                        "vram_total_mb": _f(parts[4]),
                        "power_w": _f(parts[5]),
                        "clock_mhz": _f(parts[6]),
                    }
        except Exception:
            pass
        return {
            "available": False,
            "name": "Không phát hiện GPU NVIDIA",
            "temp_c": None,
            "util_percent": None,
            "vram_used_mb": None,
            "vram_total_mb": None,
            "power_w": None,
            "clock_mhz": None,
        }

    # --- Battery ---
    def _read_battery(self) -> dict[str, Any]:
        status = SYSTEM_POWER_STATUS()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
        if not ok:
            return {"available": False, "percent": None, "charging": False, "status_text": "Không rõ"}

        pct = int(status.BatteryLifePercent)
        has_battery = (status.BatteryFlag & 128) == 0 and pct <= 100
        ac_plugged = status.ACLineStatus == 1
        charging = ac_plugged and (status.BatteryFlag & 8) != 0
        saver = status.SystemStatusFlag == 1
        life_sec = int(status.BatteryLifeTime)
        remaining_min = None if life_sec in (-1, 0xFFFFFFFF) or ac_plugged else max(0, life_sec // 60)

        if not has_battery:
            status_text = "Không có pin (nguồn trực tiếp)"
        elif charging:
            status_text = "Đang sạc"
        elif ac_plugged and pct >= 99:
            status_text = "Pin đầy (đang cắm sạc)"
        elif ac_plugged:
            status_text = "Đang cắm sạc (giữ mức / bảo vệ pin)"
        else:
            status_text = "Đang dùng pin"

        return {
            "available": has_battery,
            "percent": pct if has_battery else None,
            "ac_plugged": ac_plugged,
            "charging": charging or (ac_plugged and pct < 100),
            "battery_saver": saver,
            "remaining_min": remaining_min,
            "status_text": status_text,
        }

    # --- Disks ---
    def _read_disks(self) -> list[dict[str, Any]]:
        disks: list[dict[str, Any]] = []
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if not (bitmask & (1 << i)):
                continue
            letter = f"{chr(65 + i)}:\\"
            drive_type = ctypes.windll.kernel32.GetDriveTypeW(letter)
            if drive_type != 3:  # DRIVE_FIXED only
                continue
            try:
                usage = shutil.disk_usage(letter)
                total_gb = usage.total / (1024**3)
                used_gb = usage.used / (1024**3)
                free_gb = usage.free / (1024**3)
                pct = (usage.used / usage.total) * 100.0 if usage.total else 0.0
                disks.append(
                    {
                        "drive": f"{chr(65 + i)}:",
                        "total_gb": round(total_gb, 1),
                        "used_gb": round(used_gb, 1),
                        "free_gb": round(free_gb, 1),
                        "percent": round(pct, 1),
                    }
                )
            except OSError:
                continue
        return disks

    # --- Network I/O Speed ---
    def _read_total_net_bytes(self) -> tuple[int, int]:
        if psutil is not None:
            io_c = psutil.net_io_counters()
            return int(io_c.bytes_recv), int(io_c.bytes_sent)

        try:
            iphlpapi = ctypes.windll.iphlpapi
            size = wintypes.DWORD(0)
            iphlpapi.GetIfTable(None, ctypes.byref(size), False)
            if size.value <= 0:
                return 0, 0
            buf = ctypes.create_string_buffer(size.value)
            ret = iphlpapi.GetIfTable(buf, ctypes.byref(size), False)
            if ret != 0:
                return 0, 0
            num_entries = wintypes.DWORD.from_buffer(buf, 0).value
            row_size = ctypes.sizeof(MIB_IFROW)
            rx_total = 0
            tx_total = 0
            for idx in range(num_entries):
                offset = 4 + idx * row_size
                if offset + row_size > size.value:
                    break
                row = MIB_IFROW.from_buffer(buf, offset)
                # Ignore loopback (dwType == 24)
                if row.dwType == 24:
                    continue
                rx_total += int(row.dwInOctets)
                tx_total += int(row.dwOutOctets)
            return rx_total, tx_total
        except Exception:
            return 0, 0

    def _read_network_speed(self) -> dict[str, Any]:
        rx, tx = self._read_total_net_bytes()
        now = time.monotonic()
        down_kbps = 0.0
        up_kbps = 0.0
        if self._prev_net_bytes is not None:
            p_rx, p_tx, p_ts = self._prev_net_bytes
            dt = max(0.1, now - p_ts)
            if rx >= p_rx:
                down_kbps = round(((rx - p_rx) / 1024.0) / dt, 1)
            if tx >= p_tx:
                up_kbps = round(((tx - p_tx) / 1024.0) / dt, 1)
        self._prev_net_bytes = (rx, tx, now)
        return {
            "down_kbps": down_kbps,
            "up_kbps": up_kbps,
            "lan_ip": get_lan_ip(),
        }

    # --- Uptime ---
    def _read_uptime_sec(self) -> int:
        try:
            get_tick64 = ctypes.windll.kernel32.GetTickCount64
            get_tick64.restype = ctypes.c_uint64
            return int(get_tick64() // 1000)
        except Exception:
            return 0

    # --- Battery Health (Design vs Full Charge Capacity & Cycle Count) ---
    def get_battery_health(self, force: bool = False) -> dict[str, Any]:
        now = time.time()
        if self._battery_health is not None and not force and (now - self._battery_health_ts) < 120.0:
            return self._battery_health
        self._battery_health_ts = now
        ps = (
            "$res = @{design_mwh=$null; full_mwh=$null; cycles=$null; wear_percent=$null}; "
            "try { $s = Get-CimInstance -Namespace root\\WMI -ClassName BatteryStaticData -ErrorAction Stop | Select-Object -First 1; $res.design_mwh = $s.DesignedCapacity } catch {}; "
            "try { $f = Get-CimInstance -Namespace root\\WMI -ClassName BatteryFullChargedCapacity -ErrorAction Stop | Select-Object -First 1; $res.full_mwh = $f.FullChargedCapacity } catch {}; "
            "try { $c = Get-CimInstance -Namespace root\\WMI -ClassName BatteryCycleCount -ErrorAction Stop | Select-Object -First 1; $res.cycles = $c.CycleCount } catch {}; "
            "$res | ConvertTo-Json -Compress"
        )
        health: dict[str, Any] = {
            "design_mwh": None,
            "full_mwh": None,
            "cycles": None,
            "wear_percent": None,
            "health_percent": None,
        }
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=3.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
                raw = json.loads(proc.stdout.strip())
                design = raw.get("design_mwh")
                full = raw.get("full_mwh")
                cycles = raw.get("cycles")
                if design and full and design > 0:
                    health_pct = min(100.0, round((float(full) / float(design)) * 100.0, 1))
                    health["design_mwh"] = int(design)
                    health["full_mwh"] = int(full)
                    health["health_percent"] = health_pct
                    health["wear_percent"] = round(max(0.0, 100.0 - health_pct), 1)
                if cycles is not None and int(cycles) >= 0:
                    health["cycles"] = int(cycles)
        except Exception:
            pass
        self._battery_health = health
        return health

    # --- Kill Process (Safe Task Manager) ---
    def kill_process(self, pid: int, name: str = "") -> dict[str, Any]:
        protected = {
            "system",
            "system idle process",
            "csrss.exe",
            "wininit.exe",
            "winlogon.exe",
            "services.exe",
            "lsass.exe",
            "smss.exe",
            "svchost.exe",
            "explorer.exe",
            "dwm.exe",
        }
        if pid <= 4 or pid == os.getpid():
            return {"ok": False, "detail": "Không được phép đóng tiến trình hệ thống hoặc chính NexDesk Agent"}
        if name.lower().strip() in protected:
            return {"ok": False, "detail": f"Tiến trình hệ thống '{name}' được bảo vệ"}
        try:
            proc = subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/F"],
                capture_output=True,
                text=True,
                timeout=4.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                return {"ok": True, "detail": f"Đã đóng tiến trình PID {pid} ({name or 'app'})"}
            err = (proc.stderr or proc.stdout or "Không thể đóng tiến trình").strip()
            return {"ok": False, "detail": err}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}

    # --- Public Telemetry ---
    def collect_telemetry(self, lenovo_state: dict[str, Any] | None = None) -> dict[str, Any]:
        cpu_pct = self._read_cpu_percent()
        ram = self._read_ram()
        gpu = self._read_gpu()
        battery = self._read_battery()
        if self._battery_health is None:
            self.get_battery_health()
        if self._battery_health:
            battery.update(self._battery_health)
        disks = self._read_disks()
        network = self._read_network_speed()
        uptime_sec = self._read_uptime_sec()

        disk_c = next((d for d in disks if d["drive"].upper() == "C:"), disks[0] if disks else None)
        cpu_temp = (lenovo_state or {}).get("cpu_temp_c")

        return {
            "timestamp": time.time(),
            "uptime_sec": uptime_sec,
            "cpu": {
                "percent": cpu_pct,
                "cores_logical": os.cpu_count() or 1,
                "temp_c": cpu_temp,
            },
            "gpu": gpu,
            "ram": ram,
            "battery": battery,
            "disks": disks,
            "disk_c_free_gb": disk_c["free_gb"] if disk_c else None,
            "network": network,
            "fans": {
                "fan1_rpm": (lenovo_state or {}).get("fan1_rpm"),
                "fan2_rpm": (lenovo_state or {}).get("fan2_rpm"),
            },
        }

    # --- Hardware Scanner ---
    def scan_hardware(self, force: bool = False) -> dict[str, Any]:
        if self._hardware_profile and not force:
            return self._hardware_profile

        manufacturer = (
            _read_reg_str(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\BIOS",
                "SystemManufacturer",
            )
            if winreg
            else None
        ) or "Lenovo"
        product_name = (
            _read_reg_str(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\BIOS",
                "SystemProductName",
            )
            if winreg
            else None
        ) or "Windows Laptop"
        cpu_name = (
            _read_reg_str(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                "ProcessorNameString",
            )
            if winreg
            else None
        ) or platform.processor()
        cpu_mhz = (
            _read_reg_int(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                "~MHz",
            )
            if winreg
            else None
        )

        ram = self._read_ram()
        gpu = self._read_gpu()
        battery = self._read_battery()
        disks = self._read_disks()

        self._hardware_profile = {
            "scanned_at": time.time(),
            "hostname": socket.gethostname(),
            "os": f"{platform.system()} {platform.release()} ({platform.version()})",
            "manufacturer": manufacturer,
            "model": product_name,
            "cpu": {
                "name": cpu_name,
                "logical_cores": os.cpu_count() or 1,
                "base_mhz": cpu_mhz,
            },
            "gpu": {
                "name": gpu["name"],
                "vram_total_mb": gpu["vram_total_mb"],
                "nvidia_smi": gpu["available"],
            },
            "ram_total_gb": ram["total_gb"],
            "disks": disks,
            "battery_detected": battery["available"],
            "sensors": [
                {"name": "CPU Usage (Win32)", "supported": True},
                {"name": "GPU Temp / Util / VRAM / Power (NVIDIA)", "supported": gpu["available"]},
                {"name": "RAM Usage (Win32)", "supported": True},
                {"name": "Battery % & Charging Status", "supported": battery["available"]},
                {"name": "Disk Capacity (All Fixed Drives)", "supported": len(disks) > 0},
                {"name": "Network Speed (Upload/Download)", "supported": True},
                {"name": "COM / Serial Port Detector", "supported": True},
                {
                    "name": "CPU Package Temp / Fan Speed",
                    "supported": False,
                    "note": "Cần LibreHardwareMonitor (quyền Admin) ở giai đoạn mở rộng",
                },
            ],
        }
        return self._hardware_profile

    # --- Top Processes ---
    def get_top_processes(self, limit: int = 15) -> list[dict[str, Any]]:
        if psutil is not None:
            items = []
            for p in psutil.process_iter(["pid", "name", "memory_info"]):
                try:
                    mi = p.info["memory_info"]
                    mem_mb = round(mi.rss / (1024 * 1024), 1) if mi else 0.0
                    items.append(
                        {"pid": p.info["pid"], "name": p.info["name"] or "Unknown", "memory_mb": mem_mb}
                    )
                except Exception:
                    continue
            items.sort(key=lambda x: x["memory_mb"], reverse=True)
            return items[:limit]

        try:
            proc = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=3.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                return []
            grouped: dict[str, dict[str, Any]] = {}
            reader = csv.reader(io.StringIO(proc.stdout))
            for row in reader:
                if len(row) < 5:
                    continue
                name = row[0].strip()
                try:
                    pid = int(row[1].strip())
                except ValueError:
                    pid = 0
                mem_digits = "".join(ch for ch in row[4] if ch.isdigit())
                mem_mb = round(int(mem_digits) / 1024.0, 1) if mem_digits else 0.0
                if name in grouped:
                    grouped[name]["memory_mb"] = round(grouped[name]["memory_mb"] + mem_mb, 1)
                    grouped[name]["instances"] += 1
                else:
                    grouped[name] = {
                        "name": name,
                        "pid": pid,
                        "memory_mb": mem_mb,
                        "instances": 1,
                    }
            items = sorted(grouped.values(), key=lambda x: x["memory_mb"], reverse=True)
            return items[:limit]
        except Exception:
            return []

    # --- IoT COM Port Scanner ---
    def scan_com_ports(self) -> dict[str, Any]:
        ports: list[dict[str, Any]] = []
        if list_ports is not None:
            for p in list_ports.comports():
                desc = p.description or ""
                board_hint = _guess_board_hint(desc)
                ports.append(
                    {
                        "port": p.device,
                        "device": p.hwid or "",
                        "description": desc,
                        "board_hint": board_hint,
                    }
                )
        elif winreg is not None:
            try:
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM"
                ) as key:
                    idx = 0
                    while True:
                        try:
                            dev_name, com_port, _ = winreg.EnumValue(key, idx)
                            idx += 1
                            ports.append(
                                {
                                    "port": str(com_port),
                                    "device": str(dev_name),
                                    "description": str(dev_name),
                                    "board_hint": _guess_board_hint(str(dev_name)),
                                }
                            )
                        except OSError:
                            break
            except OSError:
                pass

        ports.sort(key=lambda x: x["port"])
        current_set = {p["port"] for p in ports}
        newly_added = sorted(current_set - self._known_com_ports) if self._known_com_ports else []
        self._known_com_ports = current_set

        for p in ports:
            p["is_new"] = p["port"] in newly_added

        return {
            "ports": ports,
            "count": len(ports),
            "newly_added": newly_added,
            "scanned_at": time.time(),
        }


def _guess_board_hint(text: str) -> str:
    low = text.lower()
    if "stlink" in low or "stm" in low or "vcp" in low:
        return "STM32 / ST-LINK"
    if "cp210" in low or "silab" in low:
        return "ESP32 (CP2102)"
    if "ch340" in low or "wch" in low:
        return "ESP32 / Arduino (CH340)"
    if "usbser" in low or "cdc" in low:
        return "USB Serial (ESP32-S3/C3 hoặc STM32)"
    if "ftdi" in low:
        return "FTDI USB-UART"
    return "Serial Device"
