@echo off
cd /d "%~dp0"
".venv\Scripts\pythonw.exe" -m app.desktop_app
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m app.desktop_app
    pause
)
