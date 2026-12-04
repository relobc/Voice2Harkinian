@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" py -3.12 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install Pillow numpy
if errorlevel 1 goto failed
echo Portraits and waveform analysis are ready. Reopen Studio.
pause
exit /b 0
:failed
echo Setup failed. See the error above.
pause
exit /b 1
