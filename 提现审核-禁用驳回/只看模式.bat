@echo off
title Withdraw-review ban - ONE read-only round (never bans, never rejects)
cd /d "%~dp0"
if not exist "%~dp0venv\Scripts\python.exe" (
  echo venv not found - running 安装.bat first ...
  call "%~dp0安装.bat"
)
if exist stop.txt del /f /q stop.txt
set APEX_LOGIN_POLL=1
echo.
echo ONE READ-ONLY round (--readonly): nothing is rejected or banned, whatever the config switches say.
echo A browser window opens. If a site shows the login page, log in YOURSELF in that window
echo (the script never types your account or password). The script waits up to 10 minutes for you,
echo then continues by itself. The window remembers the login next time.
echo Report: on your Desktop - APEX same-account ban report .txt, plus the logs folder.
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --once --readonly
echo.
echo Exit code: %ERRORLEVEL%
echo Finished. Press any key to close this window.
pause
