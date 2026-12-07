"""NexDesk IoT HTTP + WebSocket Server (Full Upgraded Windows Agent)."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from aiohttp import WSMsgType, web

from . import __version__
from .assistant import NexDeskAssistant
from .audio_meter import AudioVisualizerStreamer, MUSIC_MODES
from .automation import AutomationEngine, FocusManager
from .config import (
    HISTORY_SAVE_EVERY_TICKS,
    HOST,
    PORT,
    TELEMETRY_INTERVAL_SEC,
    WEB_DIR,
    WORKSPACES,
)
from .controller import SystemController
from .database import Database
from .discovery import DISCOVERY_UDP_PORT, UdpDiscoveryServer, UsbSerialBridge
from .fileshare import FileShareManager
from .hardware import HardwareMonitor, get_lan_ip
from .lenovo import LenovoController
from .mcu_bridge import DualMCUBridge
from .reports import build_stats_summary, export_report_html, export_telemetry_csv
from .security import SecurityManager


class NexDeskApp:
    def __init__(self, db_path: str | None = None, enable_discovery: bool = True) -> None:
        self.db = Database(db_path) if db_path else Database()
        self.hardware = HardwareMonitor()
        self.controller = SystemController(self.db)
        self.lenovo = LenovoController(self.db)
        self.automation = AutomationEngine(self.db)
        self.mcu = DualMCUBridge(self.db)
        self.security = SecurityManager(self.db)
        self.fileshare = FileShareManager()
        self.assistant = NexDeskAssistant(self)
        self.focus = FocusManager(on_complete=self._on_focus_complete)

        self.discovery = UdpDiscoveryServer(http_port=PORT, udp_port=DISCOVERY_UDP_PORT)
        self._enable_discovery = enable_discovery
        self.serial_bridge = UsbSerialBridge(on_frame=self._on_usb_serial_frame)
        self.visualizer = AudioVisualizerStreamer(
            is_active_fn=lambda: bool(self.mcu.led.get("enabled")) and (self.mcu.led.get("mode") in MUSIC_MODES),
            get_target_ip_fn=lambda: self.mcu.esp32_ip,
            get_sensitivity_fn=lambda: float(self.mcu.led.get("music_sensitivity", 1.3)),
            get_source_fn=lambda: str(self.mcu.led.get("music_source", "bass")),
            serial_write_fn=lambda lines: self.serial_bridge.write_lines(lines) if self.serial_bridge.is_connected else False,
        )
        self._loop: asyncio.AbstractEventLoop | None = None

        self.current_workspace: str = "normal"
        self.latest_telemetry: dict[str, Any] = self.hardware.collect_telemetry(self.lenovo.get_state())
        self.ws_clients: set[web.WebSocketResponse] = set()
        self._bg_task: asyncio.Task[None] | None = None
        self._tick_counter: int = 0

        self.db.add_alert(
            "info",
            "NexDesk Agent đã khởi động",
            "Hệ thống sẵn sàng kết nối từ Laptop, iPhone (PWA) và Dual-MCU ESP32 ↔ STM32F401RE.",
            source="system",
        )

    def _on_usb_serial_frame(self, frame: str) -> None:
        if self._loop and not self._loop.is_closed():
            asyncio.run_coroutine_threadsafe(self._process_inbound_uart(frame), self._loop)

    def _on_focus_complete(self, finished_phase: str) -> None:
        if finished_phase == "work":
            self.db.add_alert(
                "info",
                "Hoàn thành phiên Pomodoro!",
                f"Tuyệt vời! Đã đến giờ nghỉ ngơi {self.focus.break_minutes} phút.",
                source="focus",
            )
            self.mcu.update_led({"color": "#22C55E", "mode": "breathe", "enabled": True})
            self.mcu.play_track(10)
        else:
            self.db.add_alert(
                "info",
                "Hết giờ nghỉ ngơi",
                "Sẵn sàng quay lại phiên học tập tiếp theo.",
                source="focus",
            )
            self.mcu.update_led({"color": "#3B82F6", "mode": "solid", "enabled": True})
            self.mcu.play_track(9)
        self.mcu.sync_focus(self.focus.to_dict())

    def _apply_rule_trigger(self, rule: dict[str, Any], source: str = "automation") -> dict[str, Any]:
        alert = self.db.add_alert(
            rule.get("severity", "warning"),
            rule["name"],
            rule["message"],
            source=source,
        )
        if self.current_workspace != "silent":
            self.mcu.update_led(
                {
                    "enabled": True,
                    "color": rule.get("led_color", "#EAB308"),
                    "mode": rule.get("led_mode", "blink"),
                }
            )
            track = rule.get("dfplayer_track")
            if track:
                self.mcu.play_track(int(track), custom_text=rule.get("message"))
        return alert

    def trigger_dynamic_voice_status(self, source: str = "web") -> dict[str, Any]:
        """Build dynamic DFPlayer Mini track queue (0100..0205) for GPU/CPU temp & Battery %."""
        t = self.latest_telemetry
        gpu_t = (t.get("gpu") or {}).get("temp_c")
        cpu_t = (t.get("cpu") or {}).get("temp_c")
        bat_p = (t.get("battery") or {}).get("percent")

        tracks: list[int] = []
        parts: list[str] = []

        if cpu_t is not None:
            v = max(0, min(99, int(round(float(cpu_t)))))
            tracks.extend([201, 100 + v, 202])
            parts.append(f"Nhiệt độ CPU hiện tại là {v} độ C")
        elif gpu_t is not None:
            v = max(0, min(99, int(round(float(gpu_t)))))
            tracks.extend([200, 100 + v, 202])
            parts.append(f"Nhiệt độ GPU hiện tại là {v} độ C")

        if bat_p is not None:
            b = max(0, min(99, int(round(float(bat_p)))))
            tracks.extend([203, 100 + b, 204])
            parts.append(f"Dung lượng pin hiện tại là {b} phần trăm")

        if not tracks:
            ram_p = max(0, min(99, int(round(float(t["ram"]["percent"])))))
            tracks.extend([205, 100 + ram_p, 204])
            parts.append(f"Mức sử dụng RAM là {ram_p} phần trăm")

        spoken_text = ". ".join(parts)
        audio = self.mcu.queue_dynamic_speech(tracks, spoken_text)
        self.db.log_command(source, "speak_status", {"tracks": tracks}, "ok", spoken_text)
        return {"ok": True, "tracks": tracks, "spoken_text": spoken_text, "audio": audio}

    def build_state_payload(self) -> dict[str, Any]:
        return {
            "type": "state_update",
            "version": __version__,
            "server_time": time.time(),
            "telemetry": self.latest_telemetry,
            "workspace": {
                "current": self.current_workspace,
                "all": list(WORKSPACES.values()),
            },
            "lenovo": self.lenovo.get_state(),
            "focus": self.focus.to_dict(),
            "control": self.controller.get_state(),
            "mcu": self.mcu.to_dict(),
            "visualizer": self.visualizer.get_state(),
            "serial_bridge": self.serial_bridge.get_status(),
            "security": {"pin_enabled": self.security.is_pin_enabled()},
            "alerts_unread": self.db.count_unread_alerts(),
            "ws_clients": len(self.ws_clients),
        }

    async def broadcast_state(self) -> None:
        if not self.ws_clients:
            return
        payload = json.dumps(self.build_state_payload(), ensure_ascii=False)
        dead: list[web.WebSocketResponse] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_str(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    async def _telemetry_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                lenovo_state = await loop.run_in_executor(None, self.lenovo.refresh, False)
                telemetry = await loop.run_in_executor(
                    None, self.hardware.collect_telemetry, lenovo_state
                )
                self.latest_telemetry = telemetry
                self._tick_counter += 1

                if self._tick_counter % HISTORY_SAVE_EVERY_TICKS == 0:
                    self.db.insert_telemetry(telemetry)

                self.focus.tick()
                self.mcu.sync_telemetry(telemetry)

                # Push frames over direct USB Serial fallback if connected
                if self.serial_bridge.is_connected:
                    frames = self.mcu.build_sync_frames(
                        telemetry,
                        self.current_workspace,
                        self.lenovo.current_mode,
                        self.focus.to_dict(),
                    )
                    self.serial_bridge.write_lines(frames)
                    self.mcu.mark_hardware_heartbeat()

                triggered = self.automation.evaluate(telemetry)
                for rule in triggered:
                    self._apply_rule_trigger(rule, source="automation")

                await self.broadcast_state()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                print(f"[NexDesk] Telemetry loop warning: {exc}")

            await asyncio.sleep(TELEMETRY_INTERVAL_SEC)

    # --- Workspace ---
    def set_workspace(self, workspace_id: str, source: str = "web") -> dict[str, Any]:
        ws_id = workspace_id.strip().lower()
        if ws_id not in WORKSPACES:
            raise ValueError(f"Workspace không tồn tại: {ws_id}")
        self.current_workspace = ws_id
        ws_cfg = WORKSPACES[ws_id]
        self.mcu.sync_workspace(ws_cfg)
        if ws_cfg.get("lenovo_mode"):
            self.lenovo.set_mode(str(ws_cfg["lenovo_mode"]), source=f"workspace:{ws_id}")
        if ws_id == "study" and self.focus.state == "idle":
            self.focus.action("start")
            self.mcu.sync_focus(self.focus.to_dict())
        self.db.log_command(source, "workspace", {"id": ws_id}, "ok", f"Chuyển sang {ws_cfg['name']}")
        return ws_cfg

    # --- Dual-MCU Physical Actions ---
    def process_mcu_button(self, button_id: int, act: str = "press") -> dict[str, Any]:
        self.mcu.record_stm32_button(button_id, act)
        buttons = self.mcu.get_buttons()
        btn = next((b for b in buttons if int(b["id"]) == int(button_id)), None)
        if not btn:
            return {"ok": False, "detail": f"Không tìm thấy nút #{button_id}"}

        action = btn["action"]
        param = btn.get("param", "")
        if action == "workspace":
            ws_cfg = self.set_workspace(param or "normal", source="mcu_button")
            return {"ok": True, "button": btn, "detail": f"Đã kích hoạt {ws_cfg['name']}"}
        if action == "focus_toggle":
            st = self.focus.action("toggle")
            self.mcu.sync_focus(st)
            self.db.log_command("mcu_button", "focus_toggle", {}, "ok", f"Pomodoro -> {st['state']}")
            return {"ok": True, "button": btn, "detail": f"Pomodoro: {st['state']}"}
        if action == "lenovo_cycle":
            res = self.lenovo.cycle_mode(source="mcu_button")
            return {**res, "button": btn}
        if action == "speak_status":
            res = self.trigger_dynamic_voice_status(source="mcu_button")
            return {**res, "button": btn, "detail": f"Đọc loa: {res['spoken_text']}"}
        if action == "dfplayer_track":
            tid = int(param) if str(param).isdigit() else 1
            self.mcu.play_track(tid, force=True)
            return {"ok": True, "button": btn, "detail": f"Phát âm thanh #{tid:04d}.mp3"}
        if action == "launch_app":
            return self.controller.execute("launch_app", {"app": param}, source="mcu_button")
        return self.controller.execute(action, {"param": param}, source="mcu_button")

    def process_mcu_encoder(self, direction: str, step: int = 1) -> dict[str, Any]:
        direction = direction.lower().strip()
        step = max(1, min(10, int(step)))
        self.mcu.record_stm32_encoder(direction, step)
        modes = ["volume", "page", "brightness", "pomodoro"]

        if direction == "click":
            idx = (modes.index(self.mcu.encoder_mode) + 1) % len(modes)
            self.mcu.encoder_mode = modes[idx]
            return {"ok": True, "encoder_mode": self.mcu.encoder_mode, "detail": f"Chế độ núm xoay: {self.mcu.encoder_mode}"}

        delta = step if direction == "cw" else -step
        mode = self.mcu.encoder_mode
        if mode == "volume":
            cmd = "volume_up" if delta > 0 else "volume_down"
            return self.controller.execute(cmd, {"steps": abs(delta)}, source="mcu_encoder")
        if mode == "page":
            page = self.mcu.step_page(1 if delta > 0 else -1)
            return {"ok": True, "tft_page": page, "detail": f"Đã chuyển TFT sang trang {page}"}
        if mode == "brightness":
            cur = int(self.mcu.led["brightness"])
            led = self.mcu.update_led({"brightness": cur + delta * 5})
            return {"ok": True, "led": led, "detail": f"Độ sáng LED: {led['brightness']}%"}
        if mode == "pomodoro":
            st = self.focus.action("adjust", {"delta_minutes": delta})
            self.mcu.sync_focus(st)
            return {"ok": True, "focus": st, "detail": f"Pomodoro: {st['remaining_sec'] // 60} phút"}
        return {"ok": False, "detail": "Hướng xoay không hợp lệ"}

    async def _process_inbound_uart(self, frame: str) -> dict[str, Any]:
        self.mcu.mark_hardware_heartbeat()
        if not frame.startswith("$"):
            return {"ok": False, "detail": "Khung UART không hợp lệ"}
        body = frame[1:].split("*", 1)[0]
        parts = body.split(",")
        cmd = parts[0].upper()
        kv: dict[str, str] = {}
        for item in parts[1:]:
            if "=" in item:
                k, v = item.split("=", 1)
                kv[k.strip()] = v.strip()

        if cmd == "BTN":
            res = self.process_mcu_button(int(kv.get("id", "3")), kv.get("act", "press"))
            await self.broadcast_state()
            return res
        if cmd == "ENC":
            res = self.process_mcu_encoder(kv.get("dir", "cw"), int(kv.get("step", "1")))
            await self.broadcast_state()
            return res

        self.mcu._emit_uart("STM32 → ESP32", frame)
        await self.broadcast_state()
        return {"ok": True, "received": frame}

    # --- Security Middleware ---
    @web.middleware
    async def auth_middleware(self, request: web.Request, handler):
        path = request.path
        if not self.security.is_pin_enabled():
            return await handler(request)

        exempt_prefixes = (
            "/api/health",
            "/api/security/status",
            "/api/security/login",
            "/api/mcu/sync",
            "/api/mcu/uart",
        )
        if not path.startswith("/api/") and path != "/ws":
            return await handler(request)
        if any(path.startswith(p) for p in exempt_prefixes):
            return await handler(request)

        token = (
            request.headers.get("X-NexDesk-Token")
            or request.query.get("token")
            or request.cookies.get("nexdesk_token")
        )
        if not self.security.validate_token(token):
            return web.json_response(
                {"ok": False, "auth_required": True, "detail": "Yêu cầu nhập mã PIN bảo vệ"},
                status=401,
            )
        return await handler(request)

    # --- HTTP Handlers ---
    async def handle_index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB_DIR / "index.html")

    async def handle_health(self, request: web.Request) -> web.Response:
        lan_ip = get_lan_ip()
        return web.json_response(
            {
                "ok": True,
                "name": "NexDesk IoT Agent",
                "version": __version__,
                "lan_ip": lan_ip,
                "port": PORT,
                "iphone_url": f"http://{lan_ip}:{PORT}",
                "ws_clients": len(self.ws_clients),
                "pin_enabled": self.security.is_pin_enabled(),
                "udp_discovery_port": DISCOVERY_UDP_PORT,
            }
        )

    async def handle_hardware(self, request: web.Request) -> web.Response:
        force = request.query.get("force") == "1"
        loop = asyncio.get_running_loop()
        profile = await loop.run_in_executor(None, self.hardware.scan_hardware, force)
        bat_health = await loop.run_in_executor(None, self.hardware.get_battery_health, force)
        return web.json_response({**profile, "battery_health": bat_health})

    async def handle_telemetry(self, request: web.Request) -> web.Response:
        return web.json_response(self.build_state_payload())

    async def handle_history(self, request: web.Request) -> web.Response:
        limit = int(request.query.get("limit", "60"))
        return web.json_response({"items": self.db.get_telemetry_history(limit)})

    async def handle_processes(self, request: web.Request) -> web.Response:
        limit = int(request.query.get("limit", "15"))
        loop = asyncio.get_running_loop()
        items = await loop.run_in_executor(None, self.hardware.get_top_processes, limit)
        return web.json_response({"items": items})

    async def handle_process_kill(self, request: web.Request) -> web.Response:
        body = await request.json()
        pid = int(body.get("pid", 0))
        name = str(body.get("name", ""))
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, self.hardware.kill_process, pid, name)
        self.db.log_command(
            str(body.get("source", "web")),
            "kill_process",
            {"pid": pid, "name": name},
            "ok" if res["ok"] else "error",
            res["detail"],
        )
        return web.json_response(res, status=200 if res["ok"] else 400)

    async def handle_com_ports(self, request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        data = await loop.run_in_executor(None, self.hardware.scan_com_ports)
        if data["newly_added"]:
            ports_str = ", ".join(data["newly_added"])
            self.db.add_alert(
                "info",
                "Phát hiện cổng COM mới",
                f"Thiết bị vừa kết nối tại cổng: {ports_str}",
                source="iot_toolbox",
            )
            await self.broadcast_state()
        return web.json_response({**data, "serial_bridge": self.serial_bridge.get_status()})

    async def handle_serial_connect(self, request: web.Request) -> web.Response:
        body = await request.json()
        res = self.serial_bridge.connect(str(body.get("port", "")), int(body.get("baud", 115200)))
        await self.broadcast_state()
        return web.json_response(res, status=200 if res["ok"] else 400)

    async def handle_serial_disconnect(self, request: web.Request) -> web.Response:
        res = self.serial_bridge.disconnect()
        await self.broadcast_state()
        return web.json_response(res)

    async def handle_control(self, request: web.Request) -> web.Response:
        body = await request.json()
        cmd = str(body.get("command", ""))
        params = body.get("params") or {}
        source = str(body.get("source", "web"))
        res = self.controller.execute(cmd, params, source=source)
        if cmd == "shutdown" and res.get("ok"):
            self.mcu.play_track(13, custom_text=res["detail"])
            self.db.add_alert("warning", "Đã hẹn giờ tắt máy", res["detail"], source=source)
        if cmd != "mouse_move":
            await self.broadcast_state()
        return web.json_response(res, status=200 if res["ok"] else 400)

    async def handle_workspace(self, request: web.Request) -> web.Response:
        body = await request.json()
        try:
            ws_cfg = self.set_workspace(str(body.get("workspace", "normal")), str(body.get("source", "web")))
            await self.broadcast_state()
            return web.json_response({"ok": True, "workspace": ws_cfg, "lenovo": self.lenovo.get_state()})
        except ValueError as exc:
            return web.json_response({"ok": False, "detail": str(exc)}, status=400)

    async def handle_lenovo_get(self, request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        st = await loop.run_in_executor(None, self.lenovo.refresh, True)
        return web.json_response(st)

    async def handle_lenovo_set(self, request: web.Request) -> web.Response:
        body = await request.json()
        mode_id = str(body.get("mode", "auto"))
        source = str(body.get("source", "web"))
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, self.lenovo.set_mode, mode_id, source)
        await self.broadcast_state()
        return web.json_response(res, status=200 if res["ok"] else 400)

    async def handle_lenovo_keyboard(self, request: web.Request) -> web.Response:
        body = await request.json()
        level = int(body.get("level", 1))
        source = str(body.get("source", "web"))
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, self.lenovo.set_keyboard_light, level, source)
        await self.broadcast_state()
        return web.json_response(res, status=200 if res["ok"] else 400)

    async def handle_focus(self, request: web.Request) -> web.Response:
        body = await request.json()
        act = str(body.get("action", "toggle"))
        st = self.focus.action(act, body)
        self.mcu.sync_focus(st)
        await self.broadcast_state()
        return web.json_response({"ok": True, "focus": st})

    async def handle_rules_list(self, request: web.Request) -> web.Response:
        return web.json_response({"items": self.db.get_rules()})

    async def handle_rules_create(self, request: web.Request) -> web.Response:
        body = await request.json()
        for req_field in ("name", "metric", "operator", "threshold"):
            if req_field not in body:
                return web.json_response({"ok": False, "detail": f"Thiếu trường {req_field}"}, status=400)
        rule = self.db.create_rule(body)
        return web.json_response({"ok": True, "rule": rule}, status=201)

    async def handle_rules_patch(self, request: web.Request) -> web.Response:
        rule_id = int(request.match_info["id"])
        body = await request.json()
        updated = self.db.update_rule(rule_id, body)
        if not updated:
            return web.json_response({"ok": False, "detail": "Không tìm thấy quy tắc"}, status=404)
        return web.json_response({"ok": True, "rule": updated})

    async def handle_rules_delete(self, request: web.Request) -> web.Response:
        rule_id = int(request.match_info["id"])
        deleted = self.db.delete_rule(rule_id)
        return web.json_response({"ok": deleted}, status=200 if deleted else 404)

    async def handle_rules_test(self, request: web.Request) -> web.Response:
        rule_id = int(request.match_info["id"])
        rule = self.db.get_rule(rule_id)
        if not rule:
            return web.json_response({"ok": False, "detail": "Không tìm thấy quy tắc"}, status=404)
        alert = self._apply_rule_trigger(rule, source="automation_test")
        await self.broadcast_state()
        return web.json_response({"ok": True, "alert": alert})

    # --- MCU Endpoints ---
    async def handle_mcu_state(self, request: web.Request) -> web.Response:
        return web.json_response(self.mcu.to_dict())

    async def handle_mcu_page(self, request: web.Request) -> web.Response:
        body = await request.json()
        page = self.mcu.set_page(int(body.get("page", 1)))
        await self.broadcast_state()
        return web.json_response({"ok": True, "tft_page": page})

    async def handle_mcu_led(self, request: web.Request) -> web.Response:
        body = await request.json()
        led = self.mcu.update_led(body)
        if self.mcu.uart_log:
            self.visualizer.push_udp_frame(self.mcu.uart_log[-1]["frame"])
        await self.broadcast_state()
        return web.json_response({"ok": True, "led": led})

    async def handle_mcu_audio(self, request: web.Request) -> web.Response:
        body = await request.json()
        if "play_track" in body:
            audio = self.mcu.play_track(
                int(body["play_track"]),
                custom_text=body.get("custom_text"),
                force=bool(body.get("force", True)),
            )
        else:
            audio = self.mcu.update_audio(body)
        await self.broadcast_state()
        return web.json_response({"ok": True, "audio": audio})

    async def handle_mcu_speak_status(self, request: web.Request) -> web.Response:
        res = self.trigger_dynamic_voice_status(source="web")
        await self.broadcast_state()
        return web.json_response(res)

    async def handle_mcu_buttons_save(self, request: web.Request) -> web.Response:
        body = await request.json()
        buttons = self.mcu.set_buttons(body.get("buttons", []))
        self.db.log_command("web", "save_buttons", {"count": len(buttons)}, "ok", "Đã lưu cấu hình nút nhấn STM32")
        await self.broadcast_state()
        return web.json_response({"ok": True, "buttons": buttons})

    async def handle_mcu_button_trigger(self, request: web.Request) -> web.Response:
        body = await request.json()
        res = self.process_mcu_button(int(body.get("id", 1)), str(body.get("act", "press")))
        await self.broadcast_state()
        return web.json_response(res)

    async def handle_mcu_encoder(self, request: web.Request) -> web.Response:
        body = await request.json()
        res = self.process_mcu_encoder(str(body.get("direction", "cw")), int(body.get("step", 1)))
        await self.broadcast_state()
        return web.json_response(res)

    async def handle_mcu_sync(self, request: web.Request) -> web.Response:
        self.mcu.mark_hardware_heartbeat(request.remote)
        frames = self.mcu.build_sync_frames(
            self.latest_telemetry,
            self.current_workspace,
            self.lenovo.current_mode,
            self.focus.to_dict(),
        )
        return web.Response(text="\n".join(frames) + "\n", content_type="text/plain")

    async def handle_mcu_uart_in(self, request: web.Request) -> web.Response:
        self.mcu.mark_hardware_heartbeat(request.remote)
        raw = (await request.text()).strip()
        frame = raw
        if raw.startswith("{"):
            try:
                frame = str(json.loads(raw).get("frame", "")).strip()
            except Exception:
                frame = ""
        res = await self._process_inbound_uart(frame)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    # --- File Transfer & Shared Clipboard ---
    async def handle_files_list(self, request: web.Request) -> web.Response:
        return web.json_response({"items": self.fileshare.list_files(), "dir": str(self.fileshare.base_dir)})

    async def handle_files_upload(self, request: web.Request) -> web.Response:
        reader = await request.multipart()
        saved = []
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.filename:
                data = bytearray()
                while True:
                    chunk = await part.read_chunk(65536)
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > 100 * 1024 * 1024:
                        return web.json_response({"ok": False, "detail": "File vượt quá 100 MB"}, status=413)
                info = self.fileshare.save_bytes(part.filename, bytes(data))
                saved.append(info)
        if not saved:
            return web.json_response({"ok": False, "detail": "Không nhận được file nào"}, status=400)
        self.db.log_command("file_transfer", "upload", {"files": [s["name"] for s in saved]}, "ok", f"Đã nhận {len(saved)} file")
        return web.json_response({"ok": True, "files": saved})

    async def handle_files_download(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        target = self.fileshare.resolve_safe_path(name)
        if not target or not target.is_file():
            return web.json_response({"ok": False, "detail": "Không tìm thấy file"}, status=404)
        return web.FileResponse(
            target,
            headers={"Content-Disposition": f'attachment; filename="{target.name}"'},
        )

    async def handle_files_delete(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        ok = self.fileshare.delete_file(name)
        return web.json_response({"ok": ok}, status=200 if ok else 404)

    async def handle_clipboard_get(self, request: web.Request) -> web.Response:
        return web.json_response(self.fileshare.get_clipboard())

    async def handle_clipboard_set(self, request: web.Request) -> web.Response:
        body = await request.json()
        res = self.fileshare.set_clipboard(str(body.get("text", "")), str(body.get("source", "iphone")))
        return web.json_response(res)

    # --- Security Center ---
    async def handle_security_status(self, request: web.Request) -> web.Response:
        token = (
            request.headers.get("X-NexDesk-Token")
            or request.query.get("token")
            or request.cookies.get("nexdesk_token")
        )
        authed = self.security.validate_token(token)
        status = self.security.get_public_status() if authed else {"pin_enabled": self.security.is_pin_enabled(), "devices": []}
        return web.json_response({**status, "authenticated": authed})

    async def handle_security_login(self, request: web.Request) -> web.Response:
        body = await request.json()
        res = self.security.verify_pin(str(body.get("pin", "")), str(body.get("device", "Web Client")))
        return web.json_response(res, status=200 if res["ok"] else 401)

    async def handle_security_pin(self, request: web.Request) -> web.Response:
        body = await request.json()
        pin = body.get("pin")
        res = self.security.set_pin(pin if pin else None)
        await self.broadcast_state()
        return web.json_response(res, status=200 if res["ok"] else 400)

    async def handle_security_pair_url(self, request: web.Request) -> web.Response:
        label = str(request.query.get("label", "iPhone (QR Pairing)"))
        sess = self.security.issue_session(label)
        lan_ip = get_lan_ip()
        url = f"http://{lan_ip}:{PORT}/?pair={sess['token']}"
        return web.json_response({"ok": True, "url": url, "session_id": sess["id"]})

    async def handle_security_revoke(self, request: web.Request) -> web.Response:
        sid = request.match_info["id"]
        ok = self.security.revoke_session(sid)
        return web.json_response({"ok": ok}, status=200 if ok else 404)

    async def handle_security_revoke_all(self, request: web.Request) -> web.Response:
        cnt = self.security.revoke_all()
        return web.json_response({"ok": True, "revoked": cnt})

    # --- Statistics & Export ---
    async def handle_stats_summary(self, request: web.Request) -> web.Response:
        loop = asyncio.get_running_loop()
        hw = await loop.run_in_executor(None, self.hardware.scan_hardware, False)
        return web.json_response(build_stats_summary(self.db, hw, self.focus.to_dict()))

    async def handle_stats_export(self, request: web.Request) -> web.Response:
        fmt = request.query.get("format", "csv").lower()
        if fmt == "html":
            loop = asyncio.get_running_loop()
            hw = await loop.run_in_executor(None, self.hardware.scan_hardware, False)
            doc = export_report_html(self.db, hw, self.focus.to_dict())
            return web.Response(text=doc, content_type="text/html", charset="utf-8")
        csv_text = export_telemetry_csv(self.db, 500)
        return web.Response(
            text=csv_text,
            content_type="text/csv",
            charset="utf-8",
            headers={"Content-Disposition": 'attachment; filename="nexdesk_telemetry.csv"'},
        )

    # --- AI Assistant ---
    async def handle_ai_chat(self, request: web.Request) -> web.Response:
        body = await request.json()
        res = await self.assistant.handle_prompt(str(body.get("message", "")))
        await self.broadcast_state()
        return web.json_response(res)

    async def handle_ai_config_get(self, request: web.Request) -> web.Response:
        return web.json_response(self.assistant.get_config())

    async def handle_ai_config_set(self, request: web.Request) -> web.Response:
        body = await request.json()
        cfg = self.assistant.set_config(body.get("api_key"), body.get("model"))
        return web.json_response({"ok": True, **cfg})

    # --- Alerts & Logs ---
    async def handle_alerts(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"items": self.db.get_alerts(50), "unread": self.db.count_unread_alerts()}
        )

    async def handle_alerts_read(self, request: web.Request) -> web.Response:
        self.db.mark_alerts_read()
        await self.broadcast_state()
        return web.json_response({"ok": True})

    async def handle_alerts_clear(self, request: web.Request) -> web.Response:
        self.db.clear_alerts()
        await self.broadcast_state()
        return web.json_response({"ok": True})

    async def handle_logs(self, request: web.Request) -> web.Response:
        return web.json_response({"items": self.db.get_command_logs(40)})

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)
        self.ws_clients.add(ws)
        try:
            await ws.send_str(json.dumps(self.build_state_payload(), ensure_ascii=False))
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    if msg.data == "ping":
                        await ws.send_str("pong")
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self.ws_clients.discard(ws)
        return ws

    # --- App Factory ---
    def create_web_app(self) -> web.Application:
        app = web.Application(middlewares=[self.auth_middleware], client_max_size=105 * 1024 * 1024)
        app.router.add_get("/", self.handle_index)
        app.router.add_get("/ws", self.handle_ws)

        # Core Telemetry & Hardware
        app.router.add_get("/api/health", self.handle_health)
        app.router.add_get("/api/hardware", self.handle_hardware)
        app.router.add_get("/api/telemetry", self.handle_telemetry)
        app.router.add_get("/api/telemetry/history", self.handle_history)
        app.router.add_get("/api/processes", self.handle_processes)
        app.router.add_post("/api/processes/kill", self.handle_process_kill)

        # IoT COM & USB Serial Fallback
        app.router.add_get("/api/iot/ports", self.handle_com_ports)
        app.router.add_post("/api/iot/serial/connect", self.handle_serial_connect)
        app.router.add_post("/api/iot/serial/disconnect", self.handle_serial_disconnect)

        # Control, Workspace, Lenovo & Focus
        app.router.add_post("/api/control", self.handle_control)
        app.router.add_post("/api/workspace", self.handle_workspace)
        app.router.add_get("/api/lenovo", self.handle_lenovo_get)
        app.router.add_post("/api/lenovo/mode", self.handle_lenovo_set)
        app.router.add_post("/api/lenovo/keyboard", self.handle_lenovo_keyboard)
        app.router.add_post("/api/focus", self.handle_focus)

        # Automation
        app.router.add_get("/api/automation", self.handle_rules_list)
        app.router.add_post("/api/automation", self.handle_rules_create)
        app.router.add_patch("/api/automation/{id}", self.handle_rules_patch)
        app.router.add_delete("/api/automation/{id}", self.handle_rules_delete)
        app.router.add_post("/api/automation/{id}/test", self.handle_rules_test)

        # Dual-MCU (ESP32 <-> STM32)
        app.router.add_get("/api/mcu", self.handle_mcu_state)
        app.router.add_post("/api/mcu/page", self.handle_mcu_page)
        app.router.add_post("/api/mcu/led", self.handle_mcu_led)
        app.router.add_post("/api/mcu/audio", self.handle_mcu_audio)
        app.router.add_post("/api/mcu/speak-status", self.handle_mcu_speak_status)
        app.router.add_post("/api/mcu/buttons", self.handle_mcu_buttons_save)
        app.router.add_post("/api/mcu/button/trigger", self.handle_mcu_button_trigger)
        app.router.add_post("/api/mcu/encoder", self.handle_mcu_encoder)
        app.router.add_get("/api/mcu/sync", self.handle_mcu_sync)
        app.router.add_post("/api/mcu/uart", self.handle_mcu_uart_in)

        # File Transfer & Clipboard
        app.router.add_get("/api/files", self.handle_files_list)
        app.router.add_post("/api/files/upload", self.handle_files_upload)
        app.router.add_get("/api/files/download/{name}", self.handle_files_download)
        app.router.add_delete("/api/files/{name}", self.handle_files_delete)
        app.router.add_get("/api/clipboard", self.handle_clipboard_get)
        app.router.add_post("/api/clipboard", self.handle_clipboard_set)

        # Security Center (PIN + QR Pairing)
        app.router.add_get("/api/security/status", self.handle_security_status)
        app.router.add_post("/api/security/login", self.handle_security_login)
        app.router.add_post("/api/security/pin", self.handle_security_pin)
        app.router.add_get("/api/security/pair-url", self.handle_security_pair_url)
        app.router.add_delete("/api/security/devices/{id}", self.handle_security_revoke)
        app.router.add_post("/api/security/revoke-all", self.handle_security_revoke_all)

        # Statistics & AI Assistant
        app.router.add_get("/api/stats/summary", self.handle_stats_summary)
        app.router.add_get("/api/stats/export", self.handle_stats_export)
        app.router.add_post("/api/ai/chat", self.handle_ai_chat)
        app.router.add_get("/api/ai/config", self.handle_ai_config_get)
        app.router.add_post("/api/ai/config", self.handle_ai_config_set)

        # Alerts & Audit Logs
        app.router.add_get("/api/alerts", self.handle_alerts)
        app.router.add_post("/api/alerts/read", self.handle_alerts_read)
        app.router.add_post("/api/alerts/clear", self.handle_alerts_clear)
        app.router.add_get("/api/logs", self.handle_logs)

        # Static PWA assets
        app.router.add_static("/", path=WEB_DIR, name="static", show_index=False)

        async def _on_startup(a: web.Application) -> None:
            self._loop = asyncio.get_running_loop()
            if self._enable_discovery:
                self.discovery.start()
                self.visualizer.start()
            self._bg_task = asyncio.create_task(self._telemetry_loop())

        async def _on_cleanup(a: web.Application) -> None:
            self.discovery.stop()
            self.visualizer.stop()
            self.serial_bridge.disconnect()
            if self._bg_task:
                self._bg_task.cancel()
                try:
                    await self._bg_task
                except asyncio.CancelledError:
                    pass
            for ws in list(self.ws_clients):
                await ws.close()

        app.on_startup.append(_on_startup)
        app.on_cleanup.append(_on_cleanup)
        return app


def main() -> None:
    nexdesk = NexDeskApp()
    app = nexdesk.create_web_app()
    lan_ip = get_lan_ip()
    print("=" * 60)
    print(f"  NexDesk IoT Agent v{__version__} (Full Upgraded)")
    print(f"  Laptop Web App  : http://localhost:{PORT}")
    print(f"  iPhone PWA URL  : http://{lan_ip}:{PORT}")
    print(f"  ESP32 UDP Auto  : UDP port {DISCOVERY_UDP_PORT}")
    print("  Nhấn Ctrl+C để dừng máy chủ.")
    print("=" * 60)
    web.run_app(app, host=HOST, port=PORT, print=None)


if __name__ == "__main__":
    main()
