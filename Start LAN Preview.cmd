@echo off
cd /d "%~dp0"
python app.py --lan-preview --lan-updates
if errorlevel 1 pause
