@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" set_flag.py related_read_calibrated=true
echo Related-list reading switched ON (read only).
echo Restart the loop for it to take effect.
pause
