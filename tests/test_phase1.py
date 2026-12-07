"""End-to-end automated verification for NexDesk IoT Pro Suite (All 10 Upgrades)."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from aiohttp import FormData
from aiohttp.test_utils import AioHTTPTestCase

from agent.mcu_bridge import build_uart_frame
from agent.server import NexDeskApp


class TestNexDeskProSuite(AioHTTPTestCase):
    async def get_application(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_file = Path(self._tmpdir.name) / "test_nexdesk.db"
        self.nexdesk = NexDeskApp(db_path=str(db_file), enable_discovery=False)
        self.nexdesk.fileshare.base_dir = Path(self._tmpdir.name) / "shared"
        self.nexdesk.fileshare.base_dir.mkdir(parents=True, exist_ok=True)
        return self.nexdesk.create_web_app()

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self._tmpdir.cleanup()

    async def test_static_pwa_and_health(self):
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        html = await resp.text()
        self.assertIn("NexDesk IoT", html)
        self.assertIn("touchpadArea", html)

        for path in ("/manifest.json", "/sw.js", "/css/styles.css", "/js/app.js"):
            r = await self.client.get(path)
            self.assertEqual(r.status, 200, f"Failed static asset: {path}")

        hr = await self.client.get("/api/health")
        self.assertEqual(hr.status, 200)
        hdata = await hr.json()
        self.assertTrue(hdata["ok"])
        self.assertIn("udp_discovery_port", hdata)

    async def test_hardware_battery_health_and_safe_process_kill(self):
        hw_r = await self.client.get("/api/hardware?force=1")
        self.assertEqual(hw_r.status, 200)
        hw = await hw_r.json()
        self.assertGreater(hw["ram_total_gb"], 0)
        self.assertIn("battery_health", hw)

        # Killing protected PID 0 / system must be rejected safely
        kill_r = await self.client.post("/api/processes/kill", json={"pid": 4, "name": "System"})
        self.assertEqual(kill_r.status, 400)
        self.assertFalse((await kill_r.json())["ok"])

    async def test_lenovo_modes_and_keyboard_endpoint(self):
        r0 = await self.client.get("/api/lenovo")
        self.assertEqual(r0.status, 200)
        initial = await r0.json()
        original_mode = initial["current"]
        self.assertEqual([m["id"] for m in initial["modes"]], ["quiet", "auto", "performance"])

        try:
            for mode in ("quiet", "auto", "performance"):
                rm = await self.client.post("/api/lenovo/mode", json={"mode": mode})
                self.assertEqual(rm.status, 200)
                self.assertEqual((await rm.json())["lenovo"]["current"], mode)
        finally:
            await self.client.post("/api/lenovo/mode", json={"mode": original_mode})

        # Keyboard endpoint returns clean response (200 if Admin+supported, 400 if non-Admin)
        kb = await self.client.post("/api/lenovo/keyboard", json={"level": 1})
        self.assertIn(kb.status, (200, 400))

    async def test_dual_mcu_dynamic_speech_buttons_and_uart(self):
        frame = build_uart_frame("LED", mode="solid", color="22C55E", br=30)
        self.assertTrue(frame.startswith("$LED,"))
        self.assertRegex(frame, r"\*[0-9A-F]{2}$")

        # USB 5V power guard caps brightness <= 35 and volume <= 20 + new LED effects & speed
        led_r = await self.client.post(
            "/api/mcu/led",
            json={"brightness": 100, "color": "#3B82F6", "mode": "music_vu", "speed": 5, "music_sensitivity": 1.6},
        )
        led_data = (await led_r.json())["led"]
        self.assertEqual(led_data["brightness"], 35)
        self.assertEqual(led_data["mode"], "music_vu")
        self.assertEqual(led_data["speed"], 5)
        self.assertAlmostEqual(led_data["music_sensitivity"], 1.6)
        aud_r = await self.client.post("/api/mcu/audio", json={"volume": 30})
        self.assertEqual((await aud_r.json())["audio"]["volume"], 20)

        # Save custom button config (assign BTN 1 -> speak_status)
        save_r = await self.client.post(
            "/api/mcu/buttons",
            json={"buttons": [{"id": 1, "label": "Đọc thông số", "action": "speak_status", "param": ""}]},
        )
        self.assertEqual(save_r.status, 200)

        # Trigger dynamic voice via endpoint and verify $SPEAK appears in /api/mcu/sync
        sp_r = await self.client.post("/api/mcu/speak-status")
        self.assertEqual(sp_r.status, 200)
        sp = await sp_r.json()
        self.assertTrue(sp["ok"])
        self.assertGreater(len(sp["tracks"]), 0)

        sync_r = await self.client.get("/api/mcu/sync")
        sync_txt = await sync_r.text()
        self.assertIn("$TEL,", sync_txt)
        self.assertIn("$AUD,", sync_txt)
        self.assertIn("$SPEAK,", sync_txt)

        # Inbound STM32 UART $ENC frame
        enc_r = await self.client.post("/api/mcu/uart", data="$ENC,dir=click,step=1*00")
        self.assertEqual(enc_r.status, 200)
        self.assertEqual((await enc_r.json())["encoder_mode"], "page")

    async def test_file_transfer_and_clipboard(self):
        form = FormData()
        form.add_field("files", b"Hello NexDesk LAN Transfer!", filename="note_test.txt")
        up_r = await self.client.post("/api/files/upload", data=form)
        self.assertEqual(up_r.status, 200)
        uploaded_name = (await up_r.json())["files"][0]["name"]

        list_r = await self.client.get("/api/files")
        names = [f["name"] for f in (await list_r.json())["items"]]
        self.assertIn(uploaded_name, names)

        dl_r = await self.client.get(f"/api/files/download/{uploaded_name}")
        self.assertEqual(dl_r.status, 200)
        self.assertEqual(await dl_r.read(), b"Hello NexDesk LAN Transfer!")

        del_r = await self.client.delete(f"/api/files/{uploaded_name}")
        self.assertEqual(del_r.status, 200)

        # Clipboard history test
        cb_r = await self.client.post("/api/clipboard", json={"text": "https://nexdesk.local", "source": "iphone"})
        self.assertEqual(cb_r.status, 200)
        self.assertGreaterEqual(len((await cb_r.json())["history"]), 1)

    async def test_security_pin_and_qr_pairing(self):
        # Enable PIN
        en_r = await self.client.post("/api/security/pin", json={"pin": "2468"})
        self.assertEqual(en_r.status, 200)
        owner_tok = (await en_r.json())["token"]

        # Unauthenticated telemetry request must be rejected with 401
        unauth = await self.client.get("/api/telemetry")
        self.assertEqual(unauth.status, 401)

        # ESP32 /api/mcu/sync stays accessible without web PIN
        esp_sync = await self.client.get("/api/mcu/sync")
        self.assertEqual(esp_sync.status, 200)

        # Wrong PIN -> 401, right PIN -> 200 + token
        bad = await self.client.post("/api/security/login", json={"pin": "0000"})
        self.assertEqual(bad.status, 401)
        good = await self.client.post("/api/security/login", json={"pin": "2468", "device": "iPhone Test"})
        self.assertEqual(good.status, 200)
        iphone_tok = (await good.json())["token"]

        authed = await self.client.get("/api/telemetry", headers={"X-NexDesk-Token": iphone_tok})
        self.assertEqual(authed.status, 200)

        # Generate QR pair link with owner token
        qr_r = await self.client.get("/api/security/pair-url", headers={"X-NexDesk-Token": owner_tok})
        self.assertEqual(qr_r.status, 200)
        self.assertIn("?pair=", (await qr_r.json())["url"])

        # Disable PIN again
        dis_r = await self.client.post("/api/security/pin", json={"pin": ""}, headers={"X-NexDesk-Token": owner_tok})
        self.assertEqual(dis_r.status, 200)

    async def test_stats_export_and_ai_assistant(self):
        s_r = await self.client.get("/api/stats/summary")
        self.assertEqual(s_r.status, 200)
        self.assertIn("cpu", await s_r.json())

        csv_r = await self.client.get("/api/stats/export?format=csv")
        self.assertEqual(csv_r.status, 200)
        self.assertIn("CPU (%)", await csv_r.text())

        html_r = await self.client.get("/api/stats/export?format=html")
        self.assertEqual(html_r.status, 200)
        self.assertIn("BÁO CÁO GIÁM SÁT HỆ THỐNG NEXDESK", await html_r.text())

        ai1 = await self.client.post("/api/ai/chat", json={"message": "Kiểm tra tình trạng laptop hôm nay"})
        self.assertEqual(ai1.status, 200)
        self.assertIn("Lenovo LOQ", (await ai1.json())["reply"])

        ai2 = await self.client.post("/api/ai/chat", json={"message": "Bật Pomodoro 30 phút"})
        self.assertEqual(ai2.status, 200)
        self.assertEqual(self.nexdesk.focus.work_minutes, 30)
        self.assertEqual(self.nexdesk.focus.state, "running")

    async def test_bass_fft_isolates_kick_drum_over_vocals(self):
        import numpy as np
        from agent.audio_meter import BassBeatAnalyzer

        sr = 48000
        t = np.arange(2048, dtype=np.float32) / sr
        vocal_wave = 0.5 * np.sin(2.0 * np.pi * 1500.0 * t).astype(np.float32)
        kick_wave = 0.5 * np.sin(2.0 * np.pi * 70.0 * t).astype(np.float32)

        an_vocal = BassBeatAnalyzer(sr)
        lv_v, _, _, raw_v = an_vocal.push_and_analyze(vocal_wave, sensitivity=1.3, mode="bass")
        an_kick = BassBeatAnalyzer(sr)
        lv_k, _, bt_k, raw_k = an_kick.push_and_analyze(kick_wave, sensitivity=1.3, mode="bass", now_sec=1.0)

        # Realistic quiet-volume 190 Hz snare/clap hit (0.025 amp like Spotify @ low volume)
        snare_wave = (0.025 * np.sin(2.0 * np.pi * 190.0 * t)).astype(np.float32)
        an_snare = BassBeatAnalyzer(sr)
        lv_s, _, bt_s, raw_s = an_snare.push_and_analyze(snare_wave, sensitivity=1.3, mode="bass", now_sec=1.0)

        # 70 Hz kick -> BUM (bt=1 UP); 190 Hz snare -> CHAT (bt=2 DOWN); 1500 Hz vocal -> silent (bt=0)
        self.assertGreater(raw_k, raw_v * 20.0)
        self.assertGreater(lv_k, 50)
        self.assertEqual(bt_k, 1)
        self.assertGreater(lv_s, 50)
        self.assertEqual(bt_s, 2)
        self.assertGreater(raw_s, raw_v * 5.0)
        self.assertLess(lv_v, 10)

        # Pure singing vocal (180 Hz F0 + 540/1080 Hz harmonics + 4500 Hz 'S' sibilant) -> MUST be 0 beats!
        an_sing = BassBeatAnalyzer(sr)
        t_960 = np.arange(960, dtype=np.float32) / sr
        sing_beats = 0
        for k in range(30):
            amp = 0.08 if (k % 8 in (1, 2, 3)) else 0.01
            sib = 0.03 if (k % 8 == 1) else 0.0
            sig = (
                amp * (0.4 * np.sin(2.0 * np.pi * 180.0 * t_960)
                       + 0.5 * np.sin(2.0 * np.pi * 540.0 * t_960)
                       + 0.6 * np.sin(2.0 * np.pi * 1080.0 * t_960))
                + sib * np.sin(2.0 * np.pi * 4500.0 * t_960)
            ).astype(np.float32)
            _, _, bt_sing, _ = an_sing.push_and_analyze(sig, sensitivity=1.5, mode="bass", now_sec=k * 0.02)
            if bt_sing:
                sing_beats += 1
        self.assertEqual(sing_beats, 0)

        # Verify music_bumchat LED mode syncs cleanly to ESP32/STM32
        r_led = await self.client.post("/api/mcu/led", json={"mode": "music_bumchat", "enabled": True})
        self.assertEqual(r_led.status, 200)
        r_sync = await self.client.get("/api/mcu/sync")
        self.assertIn("mode=music_bumchat", await r_sync.text())

    async def test_websocket_realtime_stream(self):
        async with self.client.ws_connect("/ws") as ws:
            msg = await asyncio.wait_for(ws.receive_str(), timeout=4.0)
            data = json.loads(msg)
            self.assertEqual(data["type"], "state_update")
            self.assertIn("lenovo", data)
            self.assertIn("serial_bridge", data)
            await ws.send_str("ping")
            got_pong = False
            for _ in range(3):
                reply = await asyncio.wait_for(ws.receive_str(), timeout=2.0)
                if reply == "pong":
                    got_pong = True
                    break
            self.assertTrue(got_pong)


if __name__ == "__main__":
    unittest.main()
