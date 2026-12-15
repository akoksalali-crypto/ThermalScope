@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py" --desktop %*
    exit /b 0
)

if exist "%~dp0dist\ThermalScope.exe" (
    start "" "%~dp0dist\ThermalScope.exe" --desktop %*
    exit /b 0
)

start "" pythonw "%~dp0main.py" --desktop %*
endlocal
