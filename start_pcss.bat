@echo off
cd /d "C:\laragon\www\PCSS_V3"

netstat -ano | findstr ":8765 " >nul
if %errorlevel% neq 0 (
    start "PCSS Live YOLO Server" /min "C:\laragon\bin\python\python-3.10\python.exe" "ai\live_server.py"
)

timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:8000"