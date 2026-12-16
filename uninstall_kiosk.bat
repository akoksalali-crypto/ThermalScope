@echo off
setlocal
cd /d "%~dp0"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_kiosk.ps1" -Uninstall %*
set "RC=%ERRORLEVEL%"

set "HAS_NOPAUSE=0"
for %%A in (%*) do (
    if /I "%%~A"=="-NoPause" set "HAS_NOPAUSE=1"
)
if "%HAS_NOPAUSE%"=="0" (
    echo.
    pause
)

exit /b %RC%
