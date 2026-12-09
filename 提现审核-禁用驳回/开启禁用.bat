@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" set_flag.py live_ban=true ban_calibrated=true related_read_calibrated=true
echo BAN switched ON.
echo Restart the loop for it to take effect.
pause
