"""Dual-MCU Bridge & Simulator (ESP32 30-pin <-> STM32F401RE).

Generates exact UART protocol frames ($CMD,k=v*CS) matching docs/protocol.md so
Phase 1 simulation transitions cleanly into Phase 2 real hardware firmware.
"""
from __future__ import annotations

from collections import deque
import time
from typing import Any

from .config import (
    DEFAULT_BUTTONS,
    DFPLAYER_TRACKS,
    TFT_PAGES,
    USB_SAFE_MAX_DFPLAYER_VOL,
    USB_SAFE_MAX_LED_BRIGHTNESS,
)
from .database import Database


def build_uart_frame(cmd: str, **fields: Any) -> str:
    """Build XOR-checksummed UART line: $CMD,k1=v1,k2=v2*CS"""
    body_parts = [cmd.upper()]
    for k, v in fields.items():
        if v is None:
            continue
        body_parts.append(f"{k}={v}")
    body = ",".join(body_parts)
    cs = 0
    for ch in body.encode("ascii", errors="ignore"):
        cs ^= ch
    return f"${body}*{cs:02X}"


class DualMCUBridge:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.mode: str = "simulator"  # "simulator" | "hardware_wifi" | "serial"
        self.connected: bool = True
        self.last_hw_seen: float = 0.0
        self.esp32_ip: str | None = None
        self.tft_page: int = 1
        self.encoder_mode: str = "volume"  # "volume" | "page" | "brightness" | "pomodoro"
        self.usb_power_guard: bool = True

        self.led: dict[str, Any] = {
            "enabled": True,
            "color": "#22C55E",
            "mode": "solid",
            "brightness": 30,
            "speed": 3,               # 1 (chậm) .. 5 (nhanh)
            "music_sensitivity": 1.3, # 0.5 .. 2.5
            "music_source": "bass",   # bass | speaker | mic
            "bar_source": "status",   # status | cpu | ram | battery | pomodoro
        }
        self.audio: dict[str, Any] = {
            "muted": False,
            "volume": 18,
            "last_track": 1,
            "last_text": DFPLAYER_TRACKS[1],
            "last_played_at": time.time(),
            "play_seq": 1,
            "speak_seq": 0,
            "speak_tracks": [],
        }
        self.uart_log: deque[dict[str, Any]] = deque(maxlen=45)
        self._last_tel_frame_ts: float = 0.0

        self._emit_uart("ESP32 → STM32", build_uart_frame("AUD", track="0001", vol=self.audio["volume"]))
        self._emit_uart(
            "ESP32 → STM32",
            build_uart_frame("LED", mode=self.led["mode"], color=self.led["color"].lstrip("#"), br=self.led["brightness"]),
        )

    def _emit_uart(self, direction: str, frame: str) -> None:
        self.uart_log.append(
            {
                "ts": time.time(),
                "direction": direction,
                "frame": frame,
            }
        )

    def get_buttons(self) -> list[dict[str, Any]]:
        saved = self.db.get_setting("mcu_buttons")
        if isinstance(saved, list) and saved:
            return saved
        return DEFAULT_BUTTONS

    def set_buttons(self, buttons: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned = []
        for idx, b in enumerate(buttons[:6], start=1):
            cleaned.append(
                {
                    "id": idx,
                    "label": str(b.get("label", f"Nút {idx}"))[:24],
                    "action": str(b.get("action", "launch_app")),
                    "param": str(b.get("param", "")),
                }
            )
        self.db.set_setting("mcu_buttons", cleaned)
        return cleaned

    def sync_telemetry(self, telemetry: dict[str, Any]) -> None:
        """Emit UART telemetry frame every ~3s so log remains readable."""
        now = time.time()
        if now - self._last_tel_frame_ts < 3.0:
            return
        self._last_tel_frame_ts = now
        cpu = int(round(telemetry.get("cpu", {}).get("percent") or 0))
        gpu_t = telemetry.get("gpu", {}).get("temp_c")
        gpu = int(round(gpu_t)) if gpu_t is not None else -1
        ram = int(round(telemetry.get("ram", {}).get("percent") or 0))
        bat_p = telemetry.get("battery", {}).get("percent")
        bat = int(bat_p) if bat_p is not None else 100
        chg = 1 if telemetry.get("battery", {}).get("ac_plugged") else 0
        net = int(round(telemetry.get("network", {}).get("down_kbps") or 0))
        frame = build_uart_frame("TEL", cpu=cpu, gpu=gpu, ram=ram, bat=bat, chg=chg, net=net)
        self._emit_uart("ESP32 → STM32", frame)

    def set_page(self, page_id: int) -> int:
        valid_ids = [p["id"] for p in TFT_PAGES]
        if page_id not in valid_ids:
            page_id = ((page_id - 1) % len(valid_ids)) + 1
        self.tft_page = page_id
        self._emit_uart("ESP32 → STM32", build_uart_frame("PAGE", id=self.tft_page))
        return self.tft_page

    def step_page(self, delta: int) -> int:
        total = len(TFT_PAGES)
        nxt = ((self.tft_page - 1 + delta) % total) + 1
        return self.set_page(nxt)

    def update_led(self, patch: dict[str, Any]) -> dict[str, Any]:
        if "enabled" in patch:
            self.led["enabled"] = bool(patch["enabled"])
        if "color" in patch and isinstance(patch["color"], str):
            self.led["color"] = patch["color"]
        if "mode" in patch and isinstance(patch["mode"], str):
            self.led["mode"] = patch["mode"]
        if "bar_source" in patch and isinstance(patch["bar_source"], str):
            self.led["bar_source"] = patch["bar_source"]
        if "speed" in patch:
            self.led["speed"] = max(1, min(5, int(patch["speed"])))
        if "music_sensitivity" in patch:
            self.led["music_sensitivity"] = round(max(0.5, min(2.5, float(patch["music_sensitivity"]))), 2)
        if "music_source" in patch and patch["music_source"] in ("bass", "speaker", "mic", "both"):
            self.led["music_source"] = "bass" if patch["music_source"] == "both" else patch["music_source"]
        if "usb_power_guard" in patch:
            self.usb_power_guard = bool(patch["usb_power_guard"])
        if "brightness" in patch:
            br = int(patch["brightness"])
            max_br = USB_SAFE_MAX_LED_BRIGHTNESS if self.usb_power_guard else 100
            self.led["brightness"] = max(0, min(max_br, br))

        eff_mode = "off" if not self.led["enabled"] else self.led["mode"]
        eff_br = 0 if not self.led["enabled"] else self.led["brightness"]
        self._emit_uart(
            "ESP32 → STM32",
            build_uart_frame(
                "LED",
                mode=eff_mode,
                color=self.led["color"].lstrip("#"),
                br=eff_br,
                bar=self.led.get("bar_source", "status"),
                spd=self.led.get("speed", 3),
            ),
        )
        return self.led

    def update_audio(self, patch: dict[str, Any]) -> dict[str, Any]:
        if "muted" in patch:
            self.audio["muted"] = bool(patch["muted"])
        if "usb_power_guard" in patch:
            self.usb_power_guard = bool(patch["usb_power_guard"])
        if "volume" in patch:
            vol = int(patch["volume"])
            max_vol = USB_SAFE_MAX_DFPLAYER_VOL if self.usb_power_guard else 30
            self.audio["volume"] = max(0, min(max_vol, vol))
        return self.audio

    def play_track(self, track_id: int, custom_text: str | None = None, force: bool = False) -> dict[str, Any]:
        text = custom_text or DFPLAYER_TRACKS.get(track_id, f"Âm thanh #{track_id:04d}")
        if self.audio["muted"] and not force:
            return {**self.audio, "skipped_muted": True}
        self.audio["last_track"] = track_id
        self.audio["last_text"] = text
        self.audio["last_played_at"] = time.time()
        self.audio["play_seq"] = int(self.audio.get("play_seq", 0)) + 1
        self._emit_uart(
            "ESP32 → STM32",
            build_uart_frame("AUD", track=f"{track_id:04d}", vol=self.audio["volume"]),
        )
        return self.audio

    def queue_dynamic_speech(self, tracks: list[int], spoken_text: str) -> dict[str, Any]:
        """Queue a multi-clip dynamic voice announcement ($SPEAK) for DFPlayer Mini."""
        clean_tracks = [int(t) for t in tracks if int(t) > 0][:8]
        self.audio["last_text"] = spoken_text
        self.audio["last_played_at"] = time.time()
        self.audio["play_seq"] = int(self.audio.get("play_seq", 0)) + 1
        self.audio["speak_seq"] = int(self.audio.get("speak_seq", 0)) + 1
        self.audio["speak_tracks"] = clean_tracks
        tracks_str = "-".join(str(t) for t in clean_tracks)
        self._emit_uart(
            "ESP32 → STM32",
            build_uart_frame("SPEAK", seq=self.audio["speak_seq"], tracks=tracks_str),
        )
        return self.audio

    def sync_focus(self, focus_state: dict[str, Any]) -> None:
        self._emit_uart(
            "ESP32 → STM32",
            build_uart_frame(
                "POMO",
                state=focus_state["state"],
                sec=focus_state["remaining_sec"],
                tot=focus_state["total_sec"],
            ),
        )

    def sync_workspace(self, workspace: dict[str, Any]) -> None:
        self._emit_uart("ESP32 → STM32", build_uart_frame("MODE", name=workspace["id"]))
        self.set_page(int(workspace.get("tft_page", 1)))
        is_silent = workspace["id"] == "silent"
        self.audio["muted"] = is_silent
        self.update_led(
            {
                "enabled": not is_silent,
                "color": workspace.get("led_color", "#22C55E"),
                "mode": workspace.get("led_mode", "solid"),
            }
        )
        if workspace.get("track") and not is_silent:
            self.play_track(int(workspace["track"]))

    def record_stm32_button(self, button_id: int, act: str = "press") -> None:
        self._emit_uart("STM32 → ESP32", build_uart_frame("BTN", id=button_id, act=act))

    def record_stm32_encoder(self, direction: str, step: int = 1) -> None:
        self._emit_uart("STM32 → ESP32", build_uart_frame("ENC", dir=direction, step=step))

    def mark_hardware_heartbeat(self, remote_ip: str | None = None) -> None:
        self.last_hw_seen = time.time()
        self.mode = "hardware_wifi"
        self.connected = True
        if remote_ip and not remote_ip.startswith("127.") and remote_ip != "::1":
            self.esp32_ip = remote_ip

    def build_sync_frames(self, telemetry: dict[str, Any], workspace: str, lenovo_mode: str, focus_state: dict[str, Any]) -> list[str]:
        """Build compact checksummed UART lines for ESP32 -> STM32F401RE forwarding."""
        cpu = int(round(telemetry.get("cpu", {}).get("percent") or 0))
        cpu_t = telemetry.get("cpu", {}).get("temp_c")
        ct = int(round(cpu_t)) if cpu_t is not None else -1
        gpu_t = telemetry.get("gpu", {}).get("temp_c")
        gpu = int(round(gpu_t)) if gpu_t is not None else -1
        ram = int(round(telemetry.get("ram", {}).get("percent") or 0))
        bat_p = telemetry.get("battery", {}).get("percent")
        bat = int(bat_p) if bat_p is not None else 100
        chg = 1 if telemetry.get("battery", {}).get("ac_plugged") else 0
        net = int(round(telemetry.get("network", {}).get("down_kbps") or 0))

        eff_mode = "off" if not self.led["enabled"] else self.led["mode"]
        eff_br = 0 if not self.led["enabled"] else self.led["brightness"]
        bar_src = self.led.get("bar_source", "status")
        spd = int(self.led.get("speed", 3))
        aud_vol = 0 if self.audio.get("muted") else int(self.audio.get("volume", 18))
        aud_track = int(self.audio.get("last_track", 1))
        aud_seq = int(self.audio.get("play_seq", 1))
        frames = [
            build_uart_frame("TEL", cpu=cpu, ct=ct, gpu=gpu, ram=ram, bat=bat, chg=chg, net=net),
            build_uart_frame("LED", mode=eff_mode, color=self.led["color"].lstrip("#"), br=eff_br, bar=bar_src, spd=spd),
            build_uart_frame("AUD", track=f"{aud_track:04d}", vol=aud_vol, seq=aud_seq, mute=1 if self.audio.get("muted") else 0),
            build_uart_frame("MODE", name=workspace, lenovo=lenovo_mode),
            build_uart_frame("POMO", state=focus_state["state"], sec=focus_state["remaining_sec"], tot=focus_state["total_sec"]),
        ]
        if self.audio.get("speak_seq", 0) > 0 and self.audio.get("speak_tracks"):
            tracks_str = "-".join(str(t) for t in self.audio["speak_tracks"])
            frames.append(build_uart_frame("SPEAK", seq=self.audio["speak_seq"], tracks=tracks_str))
        return frames

    def to_dict(self) -> dict[str, Any]:
        hw_online = (time.time() - self.last_hw_seen) < 10.0 if self.last_hw_seen > 0 else False
        if not hw_online and self.mode == "hardware_wifi":
            self.mode = "simulator"
        return {
            "mode": self.mode,
            "hardware_online": hw_online,
            "connected": self.connected,
            "architecture": "Dual-MCU: ESP32 (30-pin) ↔ STM32F401RE",
            "usb_power_guard": self.usb_power_guard,
            "usb_safe_max_led": USB_SAFE_MAX_LED_BRIGHTNESS,
            "usb_safe_max_vol": USB_SAFE_MAX_DFPLAYER_VOL,
            "tft_page": self.tft_page,
            "tft_pages": TFT_PAGES,
            "encoder_mode": self.encoder_mode,
            "led": self.led,
            "audio": self.audio,
            "tracks": DFPLAYER_TRACKS,
            "buttons": self.get_buttons(),
            "uart_log": list(self.uart_log)[-25:],
        }
