@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" studio.py
) else (
    py -3.12 studio.py
)
if errorlevel 1 (
    echo.
    echo Studio needs Python 3.12 with Tcl/Tk. See README.md for installation and log locations.
    pause
)
