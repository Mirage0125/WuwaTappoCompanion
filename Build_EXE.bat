@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist "fonts\*.ttf" if not exist "fonts\*.otf" if not exist "fonts\*.ttc" (
  echo NOTE: No local font files found in fonts. The app will use installed fallback fonts.
)

echo This step downloads PyInstaller from PyPI if it is not installed.
py -3 -m pip install --upgrade pyinstaller
if errorlevel 1 goto build_failed
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name WuwaTappoCompanion --add-data "Launch_Tappo_Elevated.ps1;." --add-data "Cleanup_Legacy_CDP.ps1;." --add-data "assets;assets" --add-data "fonts;fonts" wuwa_tappo_companion.py
if errorlevel 1 goto build_failed

echo.
echo Build finished: dist\WuwaTappoCompanion.exe
pause
exit /b 0

:build_failed
echo.
echo Build failed. See the error above.
pause
exit /b 1
