@echo off
title Juice & Snacks Bot
cd /d "%~dp0"
echo Starting Juice & Snacks Bot on port 8001...

:: Kill any process on port 8001
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8001 " ^| findstr "LISTENING"') do (
    echo Killing PID %%a on port 8001...
    taskkill /f /pid %%a >nul 2>&1
)
timeout /t 2 /nobreak >nul

:: Seed demo data if not already seeded
echo Seeding demo data...
python seed_data.py
echo.

:: Start server on port 8001
start "JuiceSnackBot" cmd /c "uvicorn main:app --host 0.0.0.0 --port 8001 --reload"

:: Start ngrok for this bot
start "Ngrok" cmd /c "E:\NonChakApps\AI\ai_whatsapp\re_bot\ngrok.exe http 8001"

echo.
echo Server starting on http://localhost:8001
echo Ngrok starting...
timeout /t 5 /nobreak >nul
echo Dashboard: http://localhost:8001/dashboard?key=changeme123
echo.
echo Close this window to stop all services.
