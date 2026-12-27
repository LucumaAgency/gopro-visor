@echo off
cd /d "%~dp0"
if not exist entorno\Scripts\python.exe (
  echo Primero ejecuta INSTALAR.bat
  pause
  exit /b 1
)
entorno\Scripts\python visor.py %*
if errorlevel 1 pause
