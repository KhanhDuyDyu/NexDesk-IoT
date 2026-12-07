"""Configuration defaults for NexDesk IoT Phase 1."""
from pathlib import Path
import os

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
WEB_DIR = ROOT_DIR / "web"
DB_PATH = DATA_DIR / "nexdesk.db"

HOST = os.environ.get("NEXDESK_HOST", "0.0.0.0")
PORT = int(os.environ.get("NEXDESK_PORT", "8765"))
TELEMETRY_INTERVAL_SEC = float(os.environ.get("NEXDESK_INTERVAL", "1.5"))
HISTORY_SAVE_EVERY_TICKS = 4  # Lưu SQLite mỗi ~6 giây để nhẹ ổ đĩa

# Giới hạn an toàn cho nguồn 5V USB laptop (STM32 + ESP32)
USB_SAFE_MAX_LED_BRIGHTNESS = 35   # % (khuyên dùng 20-35% khi dùng nguồn USB)
USB_SAFE_MAX_DFPLAYER_VOL = 20     # 0..30 (khuyên dùng <= 20 khi dùng nguồn USB)

DFPLAYER_TRACKS = {
    1: "Xin chào, NexDesk đã sẵn sàng",
    2: "Đã kết nối với máy tính",
    3: "Mất kết nối với máy tính",
    4: "Pin laptop sắp hết, vui lòng cắm sạc",
    5: "Pin đã đạt 80 phần trăm",
    6: "Cảnh báo nhiệt độ phần cứng cao",
    7: "Bộ nhớ RAM sắp đầy",
    8: "Vui lòng kiểm tra dung lượng ổ đĩa",
    9: "Chế độ học tập đã được kích hoạt",
    10: "Đã đến giờ nghỉ ngơi",
    11: "Đã đến lúc uống nước rồi",
    12: "Tác vụ đã hoàn thành",
    13: "Máy tính sẽ tắt sau 5 phút",
    14: "Tạm biệt và hẹn gặp lại",
}

TFT_PAGES = [
    {"id": 1, "name": "Tổng quan hệ thống", "short": "CPU/GPU/RAM"},
    {"id": 2, "name": "Nhiệt độ & Hiệu năng", "short": "Thermal/GPU"},
    {"id": 3, "name": "Pin & Nguồn", "short": "Battery"},
    {"id": 4, "name": "Tốc độ mạng", "short": "Network"},
    {"id": 5, "name": "Đồng hồ & Ngày", "short": "Clock"},
    {"id": 6, "name": "Đồng hồ Pomodoro", "short": "Pomodoro"},
    {"id": 7, "name": "Chế độ & Thông báo", "short": "Workspace"},
]

WORKSPACES = {
    "normal": {
        "id": "normal",
        "name": "Bình thường",
        "icon": "🖥️",
        "led_color": "#22C55E",
        "led_mode": "solid",
        "tft_page": 1,
        "lenovo_mode": "auto",
        "track": None,
        "description": "Mặc định · Lenovo Tự động · LED xanh lá",
    },
    "study": {
        "id": "study",
        "name": "Study Mode",
        "icon": "📚",
        "led_color": "#3B82F6",
        "led_mode": "breathe",
        "tft_page": 6,
        "lenovo_mode": "quiet",
        "track": 9,
        "description": "Học tập · Lenovo Im lặng · Tự bật Pomodoro 25p & LED xanh dương",
    },
    "coding": {
        "id": "coding",
        "name": "Coding Mode",
        "icon": "💻",
        "led_color": "#A855F7",
        "led_mode": "solid",
        "tft_page": 1,
        "lenovo_mode": "auto",
        "track": 2,
        "description": "Lập trình · Lenovo Tự động · TFT theo dõi CPU/RAM & LED tím",
    },
    "iot": {
        "id": "iot",
        "name": "IoT Mode",
        "icon": "🔌",
        "led_color": "#06B6D4",
        "led_mode": "chase",
        "tft_page": 7,
        "lenovo_mode": "auto",
        "track": 2,
        "description": "Nhúng STM32/ESP32 · Lenovo Tự động · Quét cổng COM & LED cyan",
    },
    "gaming": {
        "id": "gaming",
        "name": "Gaming Mode",
        "icon": "🎮",
        "led_color": "#EC4899",
        "led_mode": "rainbow",
        "tft_page": 2,
        "lenovo_mode": "performance",
        "track": None,
        "description": "Chơi game · Lenovo Hiệu năng · TFT nhiệt độ RTX 3050 & LED cầu vồng",
    },
    "movie": {
        "id": "movie",
        "name": "Movie Mode",
        "icon": "🎬",
        "led_color": "#F59E0B",
        "led_mode": "dim",
        "tft_page": 5,
        "lenovo_mode": "quiet",
        "track": None,
        "description": "Xem phim · Lenovo Im lặng · Giảm đèn LED, điều khiển media",
    },
    "silent": {
        "id": "silent",
        "name": "Silent Mode",
        "icon": "🔕",
        "led_color": "#000000",
        "led_mode": "off",
        "tft_page": 5,
        "lenovo_mode": "quiet",
        "track": None,
        "description": "Yên tĩnh · Lenovo Im lặng · Tắt LED & tắt loa DFPlayer",
    },
}

DEFAULT_BUTTONS = [
    {"id": 1, "label": "VS Code", "action": "launch_app", "param": "vscode"},
    {"id": 2, "label": "Coding Mode", "action": "workspace", "param": "coding"},
    {"id": 3, "label": "Pomodoro", "action": "focus_toggle", "param": ""},
    {"id": 4, "label": "Khóa máy", "action": "lock", "param": ""},
    {"id": 5, "label": "Tắt tiếng", "action": "volume_mute", "param": ""},
    {"id": 6, "label": "Play / Pause", "action": "media_play_pause", "param": ""},
]

DEFAULT_AUTOMATION_RULES = [
    {
        "name": "Pin yếu dưới 20%",
        "metric": "battery_percent",
        "operator": "<=",
        "threshold": 20,
        "extra_condition": "not_charging",
        "severity": "warning",
        "led_color": "#EAB308",
        "led_mode": "blink",
        "dfplayer_track": 4,
        "message": "Pin laptop dưới 20%, vui lòng cắm sạc!",
        "cooldown_sec": 300,
        "enabled": 1,
    },
    {
        "name": "Pin đạt ngưỡng bảo vệ 80%",
        "metric": "battery_percent",
        "operator": ">=",
        "threshold": 80,
        "extra_condition": "charging",
        "severity": "info",
        "led_color": "#22C55E",
        "led_mode": "breathe",
        "dfplayer_track": 5,
        "message": "Pin laptop đã đạt 80% khi đang sạc.",
        "cooldown_sec": 900,
        "enabled": 1,
    },
    {
        "name": "GPU quá nóng (>= 82°C)",
        "metric": "gpu_temp",
        "operator": ">=",
        "threshold": 82,
        "extra_condition": "",
        "severity": "critical",
        "led_color": "#EF4444",
        "led_mode": "blink",
        "dfplayer_track": 6,
        "message": "Cảnh báo nhiệt độ GPU RTX 3050 vượt 82°C!",
        "cooldown_sec": 120,
        "enabled": 1,
    },
    {
        "name": "RAM quá tải (>= 90%)",
        "metric": "ram_percent",
        "operator": ">=",
        "threshold": 90,
        "extra_condition": "",
        "severity": "warning",
        "led_color": "#F97316",
        "led_mode": "blink",
        "dfplayer_track": 7,
        "message": "Bộ nhớ RAM vượt 90%, hãy kiểm tra ứng dụng đang mở.",
        "cooldown_sec": 180,
        "enabled": 1,
    },
    {
        "name": "Ổ C còn dưới 10 GB",
        "metric": "disk_c_free_gb",
        "operator": "<=",
        "threshold": 10,
        "extra_condition": "",
        "severity": "warning",
        "led_color": "#F97316",
        "led_mode": "solid",
        "dfplayer_track": 8,
        "message": "Ổ đĩa C còn dưới 10 GB dung lượng trống.",
        "cooldown_sec": 1800,
        "enabled": 1,
    },
]
