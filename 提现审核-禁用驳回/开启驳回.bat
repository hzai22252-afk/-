@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" set_flag.py live_reject=true
echo REJECT switched ON (one by one, 2.00).
echo Restart the loop for it to take effect.
pause
