@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist "fonts\ofont.ru_Faberge.ttf" goto missing_fonts
if not exist "fonts\Lagu Sans Regular.otf" goto missing_fonts
if not exist "assets\WuwaTappoLogo.png" goto missing_logo

echo This step downloads PyInstaller from PyPI if it is not installed.
py -3 -m pip install --upgrade pyinstaller
if errorlevel 1 goto build_failed
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name WuwaTappoCompanion --add-data "Launch_Tappo_Elevated.ps1;." --add-data "Cleanup_Legacy_CDP.ps1;." --add-data "assets;assets" --add-data "fonts;fonts" wuwa_tappo_companion.py
if errorlevel 1 goto build_failed

echo.
echo Build finished: dist\WuwaTappoCompanion.exe
pause
exit /b 0

:missing_fonts
echo ERROR: Required font files are missing from the fonts folder.
echo Restore Faberge and Lagu Sans Regular before building the EXE.
pause
exit /b 1

:missing_logo
echo ERROR: Required Wuwa Tappo logo is missing from assets.
echo Restore assets\WuwaTappoLogo.png before building the EXE.
pause
exit /b 1

:build_failed
echo.
echo Build failed. See the error above.
pause
exit /b 1
