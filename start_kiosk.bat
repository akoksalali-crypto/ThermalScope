@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py" --kiosk %*
    exit /b 0
)

if exist "%~dp0dist\ThermalScopeKiosk\ThermalScope.exe" (
    start "" "%~dp0dist\ThermalScopeKiosk\ThermalScope.exe" --kiosk %*
    exit /b 0
)

start "" pythonw "%~dp0main.py" --kiosk %*
endlocal
