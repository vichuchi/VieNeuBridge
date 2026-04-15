@echo off
setlocal

cd /d %~dp0

if exist "%~dp0ffmpeg\bin\ffmpeg.exe" set "BRIDGE_FFMPEG_EXE=%~dp0ffmpeg\bin\ffmpeg.exe"
if exist "%~dp0..\ffmpeg\bin\ffmpeg.exe" set "BRIDGE_FFMPEG_EXE=%~dp0..\ffmpeg\bin\ffmpeg.exe"
if exist "D:\TLeApp\ffmpeg\bin\ffmpeg.exe" set "BRIDGE_FFMPEG_EXE=D:\TLeApp\ffmpeg\bin\ffmpeg.exe"
if exist "D:\TLeApp\pyVidsTrans\ffmpeg\ffmpeg.exe" set "BRIDGE_FFMPEG_EXE=D:\TLeApp\pyVidsTrans\ffmpeg\ffmpeg.exe"

if not exist ..\.venv\Scripts\python.exe (
  echo [ERROR] Python venv not found at ..\.venv\Scripts\python.exe
  echo Activate or create your environment first.
  exit /b 1
)

if defined BRIDGE_FFMPEG_EXE (
  echo [INFO] Using FFmpeg: %BRIDGE_FFMPEG_EXE%
) else (
  echo [WARN] BRIDGE_FFMPEG_EXE not set; server will try PATH and fallback locations.
)

..\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8000
