@echo off
title NexDesk IoT - Windows Agent (Administrator / Lenovo WMI)
:: Yêu cầu quyền Administrator để điều khiển trực tiếp 3 chế độ quạt/tản nhiệt Lenovo LOQ
net session >nul 2>&1
if %errorLevel% neq 0 (
    powershell -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0"
:: Tự động đóng tiến trình NexDesk Agent cũ đang giữ cổng 8765 (nếu có)
powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue; if ($c) { $c | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue } }"
echo ========================================================
echo   NexDesk IoT - Administrator Mode (Lenovo WMI Ready)
echo ========================================================
python -m agent.server
pause
