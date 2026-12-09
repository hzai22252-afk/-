@echo off
title APEX ban loop
cd /d "%~dp0"
if not exist "%~dp0venv\Scripts\python.exe" (
  echo venv not found - running 安装.bat first ...
  call "%~dp0安装.bat"
)
if exist stop.txt del /f /q stop.txt
set APEX_NONINTERACTIVE=1
echo.
echo Starting APEX same-account ban loop (sites from sites.txt).
echo LIVE VERSION: reject/ban follow the config.json switches (shipped ON = will really reject and ban).
echo Run 停止.bat (or the stop icon) to stop after the current step.
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --loop
echo.
echo Exit code: %ERRORLEVEL%
echo Finished. Press any key to close this window.
pause
