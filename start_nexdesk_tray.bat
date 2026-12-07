@echo off
:: Chạy NexDesk IoT ẩn xuống khay hệ thống Windows (System Tray) với quyền Admin cho Lenovo WMI
net session >nul 2>&1
if %errorLevel% neq 0 (
    powershell -WindowStyle Hidden -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0"
:: Tự động đóng tiến trình NexDesk Agent cũ đang giữ cổng 8765 (nếu có)
powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue; if ($c) { $c | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue } }"
start "" /b powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0tools\nexdesk_tray.ps1" -ProjectDir "%~dp0"
exit /b
