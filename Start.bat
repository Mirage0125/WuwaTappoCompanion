@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo Launching Wuwa Tappo Companion...
py -3 wuwa_tappo_companion.py
if errorlevel 1 (
    echo.
    echo Wuwa Tappo Companion ended with an error. See the message above.
    pause
)
exit /b
