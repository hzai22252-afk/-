@echo off
title Withdraw-review ban - calibrate ban dialogs (never bans)
cd /d "%~dp0"
if exist stop.txt del /f /q stop.txt
set APEX_LOGIN_POLL=1
echo.
echo CALIBRATION (read-only): in the related-accounts popup it ONLY ticks accounts (the ban button there
echo takes effect immediately, so it is never clicked). In the main list it clicks the ban button, records the
echo confirm box and clicks CANCEL. Nothing is really banned or rejected.
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --calibrate-ban
echo.
echo Exit code: %ERRORLEVEL%
echo Press any key to close this window.
pause
