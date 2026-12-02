@echo off
chcp 65001 >nul
echo ============================================================
echo   DANG TAT TOAN BO SERVER CHAY NGAM (BACKEND + NGROK)...
echo ============================================================

REM 1. Stop ngrok
taskkill /F /IM ngrok.exe >nul 2>nul

REM 2. Stop Python process listening on port 5000
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":5000 " ^| findstr "LISTENING"') do (
    taskkill /F /PID %%P >nul 2>nul
)

echo [DA TAT XONG] Server ACL va duong truyen Ngrok da dung hoan toan.
timeout /t 3
