@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ============================================================
echo   BAT CHE DO CHAY NGAM (KHONG CAN GIU CUA SO TERMINAL)
echo ============================================================

set "NGROK_STATIC_DOMAIN="
set "NGROK_AUTHTOKEN="
if exist ".env" (
    for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
        if /i "%%A"=="NGROK_STATIC_DOMAIN" set "NGROK_STATIC_DOMAIN=%%B"
        if /i "%%A"=="NGROK_AUTHTOKEN" set "NGROK_AUTHTOKEN=%%B"
    )
)

set "NGROK_STATIC_DOMAIN=!NGROK_STATIC_DOMAIN:"=!"
set "NGROK_STATIC_DOMAIN=!NGROK_STATIC_DOMAIN: =!"
set "NGROK_STATIC_DOMAIN=!NGROK_STATIC_DOMAIN:https://=!"
set "NGROK_STATIC_DOMAIN=!NGROK_STATIC_DOMAIN:http://=!"

set "NGROK_EXE="
where ngrok >nul 2>nul && set "NGROK_EXE=ngrok"
if "!NGROK_EXE!"=="" (
    if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ngrok.exe" (
        set "NGROK_EXE=%LOCALAPPDATA%\Microsoft\WinGet\Links\ngrok.exe"
    )
)

if not "!NGROK_AUTHTOKEN!"=="" (
    "!NGROK_EXE!" config add-authtoken "!NGROK_AUTHTOKEN!" >nul 2>nul
)

if not exist "data" mkdir "data"

if not exist "frontend\dist\index.html" (
    echo [*] Dang build giao dien React SPA ^(frontend/dist^)...
    call npm --prefix frontend run build
)

REM Stop previous background tunnel and ALL stale uvicorn/fastapi_app processes so latest code always loads
taskkill /F /T /IM ngrok.exe >nul 2>nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'fastapi_app' -or $_.CommandLine -match 'uvicorn' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>nul
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":5000 " ^| findstr "LISTENING"') do (
    taskkill /F /T /PID %%P >nul 2>nul
)
timeout /t 2 /nobreak >nul

set "PY_EXE=python"
if exist "venv\Scripts\python.exe" set "PY_EXE=%~dp0venv\Scripts\python.exe"
echo [*] Dang khoi dong lai ACL Backend Server tren cong 5000...
powershell -NoProfile -Command "Start-Process -FilePath '!PY_EXE!' -ArgumentList '-m','uvicorn','fastapi_app:app','--reload','--host','127.0.0.1','--port','5000' -WorkingDirectory '%~dp0' -WindowStyle Hidden"
timeout /t 3 /nobreak >nul

REM Start Ngrok hidden in background
echo [*] Dang bat ngam duong truyen HTTPS co dinh...
powershell -NoProfile -Command "Start-Process -FilePath '!NGROK_EXE!' -ArgumentList 'http','--domain=!NGROK_STATIC_DOMAIN!','5000','--log=data\ngrok.log' -WorkingDirectory '%~dp0' -WindowStyle Hidden"

timeout /t 2 /nobreak >nul
echo.
echo [THANH CONG] Web da chay AN HOAN TOAN duoi nen Windows!
echo   Link Online: https://!NGROK_STATIC_DOMAIN!
echo   - Ban co the DONG het moi cua so den, web van hoat dong binh thuong.
echo   - Khi nao muon tat han Server, nhay dup file: stop_golive.bat
echo.
pause
