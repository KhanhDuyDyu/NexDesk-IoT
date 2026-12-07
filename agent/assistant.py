"""NexDesk Smart AI Assistant (Offline Vietnamese Diagnostic Engine + Optional Gemini API)."""
from __future__ import annotations

import re
from typing import Any

import aiohttp


class NexDeskAssistant:
    """Understands natural Vietnamese queries, inspects live laptop telemetry,
    executes permitted actions, and optionally enhances replies via Gemini API.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    def get_config(self) -> dict[str, Any]:
        key = self.app.db.get_setting("ai_gemini_key", "")
        return {
            "mode": "gemini_cloud" if key else "local_smart",
            "has_api_key": bool(key),
            "model": self.app.db.get_setting("ai_gemini_model", "gemini-2.0-flash"),
        }

    def set_config(self, api_key: str | None = None, model: str | None = None) -> dict[str, Any]:
        if api_key is not None:
            self.app.db.set_setting("ai_gemini_key", api_key.strip())
        if model:
            self.app.db.set_setting("ai_gemini_model", model.strip())
        return self.get_config()

    async def handle_prompt(self, message: str, source: str = "ai_chat") -> dict[str, Any]:
        text = message.strip()
        if not text:
            return {"ok": False, "reply": "Bạn hãy nhập câu hỏi hoặc lệnh điều khiển nhé."}

        low = text.lower()
        actions_taken: list[str] = []

        # --- 1. Direct Action Intents (executed immediately on Windows Agent) ---
        # Scheduled shutdown: "hẹn giờ tắt máy sau 30 phút"
        m_shut = re.search(r"(hẹn|tắt máy).{0,20}?(\d+)\s*(phút|p)", low)
        if m_shut and "hủy" not in low:
            mins = int(m_shut.group(2))
            res = self.app.controller.execute("shutdown", {"minutes": mins}, source=source)
            actions_taken.append(res["detail"])
            return {"ok": True, "reply": f"✅ {res['detail']}. Bạn có thể nhắn \"hủy tắt máy\" bất cứ lúc nào.", "actions": actions_taken}

        if "hủy tắt máy" in low or "hủy lịch tắt" in low:
            res = self.app.controller.execute("cancel_shutdown", {}, source=source)
            actions_taken.append(res["detail"])
            return {"ok": True, "reply": f"✅ {res['detail']}.", "actions": actions_taken}

        # Pomodoro with optional minutes
        if "pomodoro" in low or ("tập trung" in low and any(w in low for w in ("bật", "bắt đầu", "chạy"))):
            m_min = re.search(r"(\d+)\s*(phút|p)", low)
            if m_min:
                mins = max(1, min(120, int(m_min.group(1))))
                self.app.focus.action("configure", {"work_minutes": mins, "break_minutes": 5})
                actions_taken.append(f"Đặt Pomodoro {mins} phút")
            st = self.app.focus.action("start")
            self.app.mcu.sync_focus(st)
            actions_taken.append("Bắt đầu Pomodoro")
            return {
                "ok": True,
                "reply": f"⏱️ Đã bắt đầu phiên Pomodoro **{st['work_minutes']} phút** và đồng bộ lên ESP32/STM32!",
                "actions": actions_taken,
            }

        # Workspace modes
        ws_map = [
            (["học tập", "study"], "study"),
            (["lập trình iot", "iot"], "iot"),
            (["lập trình", "coding", "code"], "coding"),
            (["chơi game", "gaming"], "gaming"),
            (["xem phim", "movie"], "movie"),
            (["im lặng", "silent", "yên tĩnh"], "silent"),
        ]
        if any(v in low for v in ("bật", "chuyển", "chuẩn bị", "kích hoạt", "mở chế độ")):
            if "lenovo" in low or "quạt" in low or "hiệu năng" in low or "tự động" in low:
                if "hiệu năng" in low or "performance" in low:
                    res = self.app.lenovo.set_mode("performance", source=source)
                    return {"ok": res["ok"], "reply": f"🚀 {res['detail']}", "actions": [res["detail"]]}
                if "tự động" in low or "auto" in low or "cân bằng" in low:
                    res = self.app.lenovo.set_mode("auto", source=source)
                    return {"ok": res["ok"], "reply": f"⚖️ {res['detail']}", "actions": [res["detail"]]}
                if "im lặng" in low or "quiet" in low:
                    res = self.app.lenovo.set_mode("quiet", source=source)
                    return {"ok": res["ok"], "reply": f"🍃 {res['detail']}", "actions": [res["detail"]]}

            for keywords, ws_id in ws_map:
                if any(k in low for k in keywords):
                    ws_cfg = self.app.set_workspace(ws_id, source=source)
                    actions_taken.append(f"Chuyển sang {ws_cfg['name']}")
                    return {
                        "ok": True,
                        "reply": f"{ws_cfg['icon']} Đã kích hoạt **{ws_cfg['name']}** ({ws_cfg['description']}).",
                        "actions": actions_taken,
                    }

        # Speak dynamic telemetry on DFPlayer Mini
        if ("đọc" in low or "nói" in low) and any(k in low for k in ("loa", "thông số", "pin", "nhiệt độ")):
            res = self.app.trigger_dynamic_voice_status(source=source)
            actions_taken.append("Phát thông số qua loa DFPlayer")
            return {"ok": True, "reply": f"🔊 Đã gửi lệnh đọc qua loa DFPlayer Mini: *\"{res['spoken_text']}\"*", "actions": actions_taken}

        # Keyboard backlight
        if "đèn phím" in low or "bàn phím" in low:
            lvl = 0 if "tắt" in low else (2 if "mạnh" in low or "sáng nhất" in low else 1)
            res = self.app.lenovo.set_keyboard_light(lvl, source=source)
            return {"ok": res["ok"], "reply": f"⌨️ {res['detail']}", "actions": [res["detail"]]}

        # Screenshot
        if "chụp màn hình" in low:
            res = self.app.controller.execute("screenshot", {}, source=source)
            return {"ok": res["ok"], "reply": f"📸 {res['detail']}", "actions": [res["detail"]]}

        # Lock screen
        if "khóa máy" in low or "khóa màn hình" in low:
            res = self.app.controller.execute("lock", {}, source=source)
            return {"ok": res["ok"], "reply": f"🔒 {res['detail']}", "actions": [res["detail"]]}

        # --- 2. Diagnostic & Analytical Intents ---
        t = self.app.latest_telemetry
        lenovo = self.app.lenovo.get_state()

        if any(k in low for k in ("ram nhiều nhất", "ngốn ram", "chiếm nhiều ram", "ứng dụng nào")):
            procs = self.app.hardware.get_top_processes(5)
            lines = [f"• **{p['name']}**: {p['memory_mb']} MB" for p in procs]
            reply = (
                f"📊 **RAM hiện tại:** {t['ram']['used_gb']}/{t['ram']['total_gb']} GB ({t['ram']['percent']}%).\n"
                f"Top 5 ứng dụng tiêu tốn nhiều RAM nhất:\n" + "\n".join(lines)
            )
            return {"ok": True, "reply": reply, "actions": actions_taken}

        if any(k in low for k in ("chậm", "lag", "nóng", "quá nhiệt", "tại sao")):
            procs = self.app.hardware.get_top_processes(3)
            issues = []
            if t["cpu"]["percent"] >= 75:
                issues.append(f"CPU đang tải cao ({t['cpu']['percent']}%)")
            if t["ram"]["percent"] >= 82:
                issues.append(f"RAM gần đầy ({t['ram']['percent']}%, nặng nhất là {procs[0]['name']} - {procs[0]['memory_mb']} MB)" if procs else f"RAM cao ({t['ram']['percent']}%)")
            if t["gpu"].get("temp_c") and t["gpu"]["temp_c"] >= 78:
                issues.append(f"GPU RTX 3050 đang nóng ({t['gpu']['temp_c']}°C)")
            if t["cpu"].get("temp_c") and t["cpu"]["temp_c"] >= 82:
                issues.append(f"CPU đang nóng ({t['cpu']['temp_c']}°C)")
            if t.get("disk_c_free_gb") is not None and t["disk_c_free_gb"] < 15:
                issues.append(f"Ổ C chỉ còn {t['disk_c_free_gb']} GB trống")

            if issues:
                diag = "⚠️ Phát hiện các nguyên nhân chính:\n" + "\n".join(f"• {x}" for x in issues)
                diag += "\n\n💡 **Đề xuất:** Đóng bớt tiến trình nặng ở tab *Phần cứng & Tiến trình* hoặc chuyển Lenovo sang chế độ *Tự động / Hiệu năng* để tăng tốc quạt tản nhiệt."
            else:
                diag = (
                    f"✅ Hiện tại máy hoạt động khá ổn định: CPU **{t['cpu']['percent']}%**, "
                    f"RAM **{t['ram']['percent']}%**, GPU **{t['gpu'].get('temp_c') or '--'}°C**, "
                    f"chế độ Lenovo **{lenovo['current']}**."
                )
            return {"ok": True, "reply": diag, "actions": actions_taken}

        if any(k in low for k in ("tình trạng", "kiểm tra", "hôm nay", "tổng quan", "thống kê")):
            bat = t["battery"]
            wear = f" (độ chai {bat['wear_percent']}%, {bat['cycles']} chu kỳ)" if bat.get("wear_percent") is not None else ""
            fan_txt = ""
            if lenovo.get("fan1_rpm") is not None:
                fan_txt = f"\n• **Quạt tản nhiệt:** Fan 1 = {lenovo['fan1_rpm']} RPM, Fan 2 = {lenovo.get('fan2_rpm') or 0} RPM"
            cpu_t = f" · {t['cpu']['temp_c']}°C" if t["cpu"].get("temp_c") else ""
            reply = (
                f"🖥️ **Báo cáo nhanh Lenovo LOQ hiện tại:**\n"
                f"• **CPU:** {t['cpu']['percent']}%{cpu_t}\n"
                f"• **GPU RTX 3050:** {t['gpu'].get('util_percent') or 0}% · {t['gpu'].get('temp_c') or '--'}°C · {t['gpu'].get('power_w') or '--'} W\n"
                f"• **RAM:** {t['ram']['used_gb']}/{t['ram']['total_gb']} GB ({t['ram']['percent']}%)\n"
                f"• **Pin:** {bat.get('percent')}% — {bat.get('status_text')}{wear}\n"
                f"• **Ổ C trống:** {t.get('disk_c_free_gb')} GB\n"
                f"• **Lenovo Mode:** {lenovo['current'].upper()} · **Workspace:** {self.app.current_workspace.upper()}{fan_txt}\n"
                f"• **Pomodoro hoàn thành:** {self.app.focus.completed_sessions} phiên"
            )
            return {"ok": True, "reply": reply, "actions": actions_taken}

        # --- 3. Optional Gemini Cloud API fallback for open-ended questions ---
        api_key = self.app.db.get_setting("ai_gemini_key", "")
        if api_key:
            cloud_reply = await self._ask_gemini(api_key, text, t, lenovo)
            if cloud_reply:
                return {"ok": True, "reply": cloud_reply, "actions": actions_taken, "provider": "gemini"}

        return {
            "ok": True,
            "reply": (
                "🤖 Mình có thể giúp bạn trực tiếp với các lệnh sau (không cần API key):\n"
                "• *\"Kiểm tra tình trạng laptop hôm nay\"*\n"
                "• *\"Tại sao máy đang nóng / chậm?\"*\n"
                "• *\"Ứng dụng nào đang ngốn RAM nhất?\"*\n"
                "• *\"Bật chế độ học tập\"* / *\"Chuyển Lenovo sang hiệu năng\"*\n"
                "• *\"Bật Pomodoro 45 phút\"* / *\"Hẹn giờ tắt máy sau 30 phút\"*\n"
                "• *\"Đọc thông số qua loa\"* / *\"Chụp màn hình\"* / *\"Bật đèn phím\"*\n\n"
                "*(Nếu muốn hỏi đáp mở rộng, bạn có thể nhập Gemini API Key ở ngay khung cấu hình bên cạnh.)*"
            ),
            "actions": actions_taken,
        }

    async def _ask_gemini(
        self, api_key: str, question: str, t: dict[str, Any], lenovo: dict[str, Any]
    ) -> str | None:
        model = self.app.db.get_setting("ai_gemini_model", "gemini-2.0-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        ctx = (
            f"Bạn là trợ lý NexDesk IoT trên laptop Lenovo LOQ Windows 11. Trả lời ngắn gọn bằng tiếng Việt.\n"
            f"Thông số thực tế: CPU {t['cpu']['percent']}% (temp {t['cpu'].get('temp_c')}C), "
            f"GPU RTX 3050 {t['gpu'].get('util_percent')}% ({t['gpu'].get('temp_c')}C), "
            f"RAM {t['ram']['used_gb']}/{t['ram']['total_gb']}GB ({t['ram']['percent']}%), "
            f"Pin {t['battery'].get('percent')}% ({t['battery'].get('status_text')}), "
            f"Lenovo Mode: {lenovo['current']}.\n"
            f"Câu hỏi người dùng: {question}"
        )
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url,
                    json={"contents": [{"parts": [{"text": ctx}]}]},
                    timeout=aiohttp.ClientTimeout(total=12),
                ) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    return data["candidates"][0]["content"]["parts"][0]["text"]
        except Exception:
            return None
