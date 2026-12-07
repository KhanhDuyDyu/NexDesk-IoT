@echo off
title NexDesk IoT - Windows Agent
cd /d "%~dp0"
echo ============================================
echo   NexDesk IoT - Windows Agent & Web App
echo ============================================
python -m agent.server
pause
