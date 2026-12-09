@echo off
title Install - withdraw-review ban (live version)
cd /d "%~dp0"
echo.
echo === One-click install: Python venv + packages + Chromium ===
echo.
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo Python 3.9 or newer was not found. Install it from https://www.python.org/downloads/
  echo and tick "Add Python to PATH", then double-click 安装.bat again.
  pause
  exit /b 1
)
if not exist "%~dp0venv\Scripts\python.exe" (
  echo Creating venv ...
  %PY% -m venv venv
  if errorlevel 1 ( echo venv failed & pause & exit /b 1 )
)
"%~dp0venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo pip install failed & pause & exit /b 1 )
"%~dp0venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 ( echo playwright install failed & pause & exit /b 1 )
echo.
echo Install finished. Now double-click 开始运行.bat (live) or 只看模式.bat (look only)
pause
