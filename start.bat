@echo off
cd /d "%~dp0"
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
set "PY=%LOCALAPPDATA%\Programs\Python\Python313"
"%PY%\python.exe" -c "import importlib.util as u, sys; sys.exit(not all(map(u.find_spec, ['anthropic', 'faster_whisper', 'sounddevice', 'kokoro_onnx', 'webview', 'segno'])))" || "%PY%\python.exe" -m pip install anthropic faster-whisper sounddevice numpy kokoro-onnx pywebview segno
start "" "%PY%\pythonw.exe" main.py
