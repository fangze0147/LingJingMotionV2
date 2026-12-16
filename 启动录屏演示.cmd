@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -m main.demo_recording %*
if errorlevel 1 pause
