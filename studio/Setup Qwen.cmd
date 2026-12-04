@echo off
setlocal
cd /d "%~dp0"
py -3.12 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
echo.
echo For NVIDIA CUDA, use the Windows installation selector at https://pytorch.org/get-started/locally/
echo After this setup, use that pip command with ".venv\Scripts\python.exe" -m pip.
echo.
".venv\Scripts\python.exe" -m pip install qwen-tts
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -c "import torch; print('PyTorch', torch.__version__, '| CUDA available:', torch.cuda.is_available()); from qwen_tts import Qwen3TTSModel"
if errorlevel 1 goto failed
echo Setup finished. Qwen model files download on first use.
pause
exit /b 0
:failed
echo Setup failed. Check the error above and the Windows setup notes in README.md.
pause
exit /b 1
