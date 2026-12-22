@echo off
chcp 65001 >nul
cd /d "%~dp0\.."
set "PORT=%~1"
if "%PORT%"=="" set "PORT=8788"
echo Starting Kaogong Autoloop at http://127.0.0.1:%PORT%
py -3 backend\server.py --port %PORT%
