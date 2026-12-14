@echo off
chcp 65001 >nul
echo ============================================================
echo   DANG TAT TOAN BO SERVER CHAY NGAM (BACKEND + NGROK)...
echo ============================================================

REM 1. Stop ngrok
taskkill /F /T /IM ngrok.exe >nul 2>nul

REM 2. Stop ALL uvicorn / fastapi_app Python processes (both parent watcher and worker)
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'fastapi_app' -or $_.CommandLine -match 'uvicorn' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>nul

REM 3. Stop any remaining process listening on port 5000 (with /T tree kill)
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":5000 " ^| findstr "LISTENING"') do (
    taskkill /F /T /PID %%P >nul 2>nul
)

echo [DA TAT XONG] Server ACL va duong truyen Ngrok da dung hoan toan.
timeout /t 2
