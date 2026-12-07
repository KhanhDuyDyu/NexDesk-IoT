# NexDesk IoT

Hệ thống giám sát, tự động hóa và điều khiển Laptop thông minh tích hợp cụm phần cứng **Dual-MCU (ESP32 30-pin ↔ STM32F401RE)**, **Windows Agent (Python 3.12)** và **Web App PWA** cho Laptop & iPhone.

## Tài liệu báo cáo dự án
- **Báo cáo kỹ thuật (Tiếng Việt — PDF):** [Bao_Cao_Du_An_NexDesk_IoT.pdf](Bao_Cao_Du_An_NexDesk_IoT.pdf)
- **Báo cáo kỹ thuật (Tiếng Việt — Word):** [Bao_Cao_Du_An_NexDesk_IoT.docx](Bao_Cao_Du_An_NexDesk_IoT.docx)
- **Technical Project Report (English — PDF):** [NexDesk_IoT_Project_Report_EN.pdf](NexDesk_IoT_Project_Report_EN.pdf)
- **Giao thức truyền tin UART / API:** [docs/protocol.md](docs/protocol.md)

## Tính năng chính
- **Giám sát phần cứng thời gian thực:** CPU, RAM, GPU NVIDIA (`nvidia-smi`), Pin & độ chai pin WMI, Ổ đĩa, Tốc độ mạng, Top tiến trình & đóng tiến trình an toàn.
- **Điều khiển phần cứng Lenovo LOQ 2 lớp:** Chuyển chế độ tản nhiệt (`Quiet` / `Auto` / `Performance`), đọc tốc độ quạt, nhiệt độ CPU và điều chỉnh đèn nền bàn phím qua Lenovo WMI (Admin) kèm fallback Windows Power Overlay.
- **Web App PWA (10 tab — Laptop & iPhone):** Dashboard, Phần cứng, Điều khiển từ xa & Touchpad cảm ứng + Slide PowerPoint, Dual-MCU Hub, Chia sẻ File & Clipboard LAN, Pomodoro, Automation Engine, Trợ lý AI tiếng Việt, Thống kê & Bảo mật PIN/QR, IoT COM & USB Serial Fallback.
- **Nhảy LED theo nhạc 50/100 FPS (WASAPI + FFT 2048 + Vocal Guard):** Tách nhịp **Bùm (Kick chạy lên)** và **Chát (Snare chạy xuống)** chống nhầm giọng hát ca sĩ, dựng hình **100 FPS** dịu mắt bằng đường cong gamma bậc 2 cùng tổng cộng **19 hiệu ứng LED WS2812B**.
- **Giọng nói tiếng Việt động (DFPlayer Mini):** 120 file MP3 tiếng Việt có sẵn trong `sd_card/mp3/`, tự động ghép câu đọc nhiệt độ CPU/GPU và phần trăm pin thực tế.
- **Dual-MCU kết nối linh hoạt:** Tự động tìm IP qua UDP `42100`, truyền nhạc siêu tốc qua UDP `42101`, và hỗ trợ chế độ dự phòng qua cáp USB Serial. An toàn nguồn USB 5V (`LED ≤ 35%`, `DFPlayer ≤ 20/30`).

## Cấu trúc thư mục
- `agent/` — Windows Agent (15 module Python 3.12 + `aiohttp` + `sqlite3` + `ctypes` + `numpy`)
- `web/` — Giao diện Web App PWA (HTML/CSS/JS)
- `firmware/esp32_bridge/` — Firmware cầu nối Wi-Fi/UDP/USB cho ESP32 (Arduino IDE)
- `firmware/NexDeskIoT_STM32/` — Firmware thời gian thực cho STM32F401RE (STM32CubeIDE)
- `sd_card/mp3/` — 120 tệp âm thanh tiếng Việt cho thẻ nhớ MicroSD DFPlayer Mini
- `tools/` — Script tạo âm thanh TTS và chạy khay hệ thống Windows Tray
- `tests/` — Bộ kiểm thử tự động (`9/9` bài kiểm thử đạt)

## Khởi chạy nhanh trên Windows 11
1. Nạp firmware cho ESP32 (điền `WIFI_SSID` và `WIFI_PASS` trong `esp32_nexdesk_bridge.ino`) và STM32F401RE (`firmware/NexDeskIoT_STM32`).
2. Chạy `start_nexdesk_admin.bat` (hoặc `start_nexdesk_tray.bat` để chạy ngầm khay hệ thống).
3. Mở **Laptop:** `http://localhost:8765` | **iPhone (cùng Wi-Fi):** `http://<LAN-IP>:8765` (hỗ trợ *Add to Home Screen* và quét QR).
4. Chạy kiểm thử tự động:
   ```powershell
   python -m unittest discover -s tests -v
   ```
