@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist "icon.ico" goto missing_icon
if not exist "fonts\ofont.ru_Faberge.ttf" goto missing_fonts
if not exist "fonts\Lagu Sans Regular.otf" goto missing_fonts
if not exist "assets\ui_bundle_parts\01.b64" goto missing_logo
if not exist "assets\ui_bundle_parts\10.b64" goto missing_logo
if not exist "scripts\auto_update_exe.ps1" goto missing_logo
if not exist "scripts\restart_companion.ps1" goto missing_restart_helper

echo This step downloads PyInstaller from PyPI if it is not installed.
py -3 -m pip install --upgrade pyinstaller
if errorlevel 1 goto build_failed
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name WuwaTappoCompanion --icon=icon.ico --add-data "icon.ico;." --add-data "Launch_Tappo_Elevated.ps1;." --add-data "Cleanup_Legacy_CDP.ps1;." --add-data "assets;assets" --add-data "fonts;fonts" --add-data "scripts;scripts" wuwa_tappo_companion.py
if errorlevel 1 goto build_failed

echo.
echo Build finished: dist\WuwaTappoCompanion.exe
pause
exit /b 0

:missing_icon
echo ERROR: Required application icon icon.ico is missing.
echo Restore icon.ico before building the EXE.
pause
exit /b 1

:missing_restart_helper
echo ERROR: Required manual restart helper scripts\restart_companion.ps1 is missing.
pause
exit /b 1

:missing_fonts
echo ERROR: Required font files are missing from the fonts folder.
echo Restore Faberge and Lagu Sans Regular before building the EXE.
pause
exit /b 1

:missing_logo
echo ERROR: Required Companion image bundle or EXE updater is missing.
echo Restore the uploaded assets bundle and scripts\auto_update_exe.ps1 before building the EXE.
pause
exit /b 1

:build_failed
echo.
echo Build failed. See the error above.
pause
exit /b 1
