# Data Contract & Giao thức truyền tin NexDesk IoT

Tài liệu này định nghĩa chuẩn trao đổi dữ liệu thống nhất giữa **Windows Agent**, **Web App (PWA)** và cụm **Dual-MCU (ESP32 30 chân ↔ STM32F401RE)** để Giai đoạn 1 (giả lập) và Giai đoạn 2 (phần cứng thật) tương thích 100%.

## 1. Windows Agent ↔ Web App (REST API & WebSocket)
- **WebSocket:** `ws://<host>:8765/ws`
  - Agent đẩy gói `state_update` mỗi ~1.5 giây gồm: `telemetry`, `focus`, `workspace`, `mcu`, `alerts_unread`.
  - Web App có thể gửi lệnh nhanh hoặc gọi REST API.
- **REST API chính:**
  - `GET /api/health` — Kiểm tra trạng thái & thông tin địa chỉ truy cập LAN cho iPhone.
  - `GET /api/hardware` — Quét cấu hình phần cứng laptop (Hardware Scanner).
  - `GET /api/telemetry` — Thông số hiện tại.
  - `GET /api/telemetry/history?limit=60` — Lịch sử hiệu năng từ SQLite.
  - `GET /api/processes` — Top ứng dụng tiêu tốn RAM.
  - `GET /api/iot/ports` — Danh sách cổng COM hiện tại (phát hiện cổng mới cắm).
  - `POST /api/control` — Thực thi lệnh điều khiển laptop (`lock`, `sleep`, `shutdown`, `cancel_shutdown`, `volume_up`, `volume_down`, `volume_mute`, `media_play_pause`, `media_next`, `media_prev`, `launch_app`).
  - `POST /api/workspace` — Chuyển chế độ làm việc (`study`, `coding`, `iot`, `gaming`, `movie`, `silent`, `normal`).
  - `POST /api/focus` — Điều khiển Pomodoro (`start`, `pause`, `reset`, `configure`).
  - `GET/POST/PATCH/DELETE /api/automation` — Quản lý & chạy thử quy tắc tự động hóa.
  - `GET/POST /api/mcu/*` — Cấu hình màn hình TFT, LED WS2812B, DFPlayer Mini, giả lập nút nhấn / Rotary Encoder.
  - `GET /api/alerts` & `POST /api/alerts/read` — Trung tâm thông báo.
  - `GET /api/logs` — Lịch sử thực thi lệnh (Security log).

## 2. Giao thức UART giữa ESP32 ↔ STM32F401RE (115200 bps, 8N1)
Định dạng bản tin text nhẹ, dễ parse trên STM32 (kết thúc bằng `\n`, có XOR checksum 2 ký tự hex):

```text
$<CMD>,<key>=<val>,<key>=<val>*<CS>\n
```

### Chiều ESP32 → STM32F401RE
| Lệnh | Ví dụ | Ý nghĩa |
|---|---|---|
| `TEL` | `$TEL,cpu=32,gpu=47,ram=64,bat=81,chg=1,net=125*4A` | Cập nhật dữ liệu hiển thị TFT |
| `PAGE` | `$PAGE,id=1*1F` | Chuyển trang TFT (1..7) |
| `LED` | `$LED,mode=solid,color=22C55E,br=30*5B` | Đặt hiệu ứng & độ sáng LED (mặc định ≤ 30% cho nguồn USB) |
| `AUD` | `$AUD,track=0004,vol=18*3C` | Phát file MP3 trên DFPlayer Mini (giới hạn vol ≤ 20 cho nguồn USB) |
| `POMO` | `$POMO,state=run,sec=1420,tot=1500*2D` | Đồng bộ đồng hồ Pomodoro |
| `MODE` | `$MODE,name=coding*6E` | Đồng bộ chế độ làm việc |

### Chiều STM32F401RE → ESP32
| Lệnh | Ví dụ | Ý nghĩa |
|---|---|---|
| `BTN` | `$BTN,id=1,act=press*12` | Nút nhấn 1..6 (`press`, `double`, `hold`) |
| `ENC` | `$ENC,dir=cw,step=1*34` | Xoay Rotary Encoder (`cw`, `ccw`, `click`) |
| `ACK` | `$ACK,ok=1*09` | Xác nhận nhận lệnh |

## 3. Bảng mã file âm thanh DFPlayer Mini (Thẻ MicroSD 2GB)
Lưu trong thư mục `/mp3/` trên thẻ MicroSD theo chuẩn `0001.mp3` .. `0014.mp3`:
- `0001.mp3`: Xin chào, NexDesk đã sẵn sàng
- `0002.mp3`: Đã kết nối với máy tính
- `0003.mp3`: Mất kết nối với máy tính
- `0004.mp3`: Pin laptop sắp hết, vui lòng cắm sạc
- `0005.mp3`: Pin đã đạt 80 phần trăm
- `0006.mp3`: Cảnh báo nhiệt độ cao
- `0007.mp3`: Bộ nhớ RAM sắp đầy
- `0008.mp3`: Vui lòng kiểm tra dung lượng ổ đĩa
- `0009.mp3`: Chế độ học tập đã được kích hoạt
- `0010.mp3`: Đã đến giờ nghỉ ngơi
- `0011.mp3`: Đã đến lúc uống nước rồi
- `0012.mp3`: Tác vụ đã hoàn thành
- `0013.mp3`: Máy tính sẽ tắt sau 5 phút
- `0014.mp3`: Tạm biệt và hẹn gặp lại
