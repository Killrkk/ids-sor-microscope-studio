@echo off
echo ============================================================
echo   IDS UI-5260CP-M-GL Camera Network Setup (Ethernet 2)
echo ============================================================
echo.

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Please RIGHT-CLICK this file and choose "Run as administrator".
    echo.
    pause
    exit /b 1
)

echo [1/4] Setting Ethernet 2 (USB 2.5GbE adapter) to 192.168.20.1 / 255.255.255.0...
netsh interface ip set address name="Ethernet 2" source=static addr=192.168.20.1 mask=255.255.255.0 gateway=none

echo [2/4] Restarting Ethernet 2 adapter...
powershell -NoProfile -Command "Restart-NetAdapter -Name 'Ethernet 2'"
timeout /t 4 /nobreak >nul

echo [3/4] Restarting IDS ueye_eth kernel driver...
sc stop ueye_eth >nul 2>&1
timeout /t 2 /nobreak >nul
sc start ueye_eth >nul 2>&1
timeout /t 4 /nobreak >nul

echo [4/4] Configuring camera IP (192.168.20.10) and capturing test image...
cd /d "%~dp0"
"C:\Users\akhil\AppData\Local\Programs\Python\Python313\python.exe" configure_ids_camera.py

echo.
echo Done! You can now tell Antigravity it finished (or check camera_test.png).
pause
