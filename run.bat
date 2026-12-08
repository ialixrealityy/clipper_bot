@echo off
rem Ejecuta Clipper con ffmpeg local. Ejemplo:  run.bat process "https://www.youtube.com/watch?v=XXXX" --open
cd /d "%~dp0"
rem Evita cuelgues en la descarga del modelo de Whisper en algunas redes
set "HF_HUB_DISABLE_XET=1"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
for /f "delims=" %%B in ('dir /s /b "%~dp0ffmpeg\ffmpeg.exe" 2^>nul') do set "PATH=%%~dpB;%PATH%"
for /f "delims=" %%B in ('dir /s /b "%~dp0..\ffmpeg\ffmpeg.exe" 2^>nul') do set "PATH=%%~dpB;%PATH%"
if not exist ".venv\Scripts\python.exe" (
  echo Primero ejecuta setup.bat
  exit /b 1
)
".venv\Scripts\python.exe" -m clipper %*
exit /b %ERRORLEVEL%
