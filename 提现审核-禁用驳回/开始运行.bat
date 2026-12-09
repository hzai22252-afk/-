@echo off
title Withdraw-review ban - ONE LIVE round (will really reject and ban)
cd /d "%~dp0"
if not exist "%~dp0venv\Scripts\python.exe" (
  echo venv not found - running 安装.bat first ...
  call "%~dp0安装.bat"
)
if exist stop.txt del /f /q stop.txt
set APEX_LOGIN_POLL=1
echo.
echo ============================================================
echo  LIVE VERSION. This ONE round WILL REALLY REJECT disabled
echo  accounts' pending withdrawals AND REALLY BAN accounts that
echo  match the rules. In the related-accounts popup the ban
echo  button takes effect at once (NO second confirmation).
echo  To only look (read-only): use 只看模式.bat, or set
echo  live_ban=false and live_reject=false in config.json
echo ============================================================
echo A browser window opens. If a site shows the login page, log in YOURSELF in that window
echo (the script never types your account or password). The script waits up to 10 minutes for you,
echo then continues by itself. The window remembers the login next time.
echo Report: on your Desktop - APEX same-account ban report .txt, plus the logs folder.
echo Sites to run: edit sites.txt (first time: keep only 1 site).
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --once
echo.
echo Exit code: %ERRORLEVEL%
echo Finished. Press any key to close this window.
pause
