@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" set_flag.py live_reject=false live_ban=false
echo Reject and ban switched OFF (read-only).
echo Restart the loop for it to take effect.
pause
