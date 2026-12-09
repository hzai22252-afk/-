@echo off
title 安装（只做一次）
cd /d "%~dp0"
echo.
echo === 一键安装：Python 虚拟环境 + 依赖包 + Chromium 浏览器 ===
echo.
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo 没找到 Python 3.9 以上。请到 https://www.python.org/downloads/ 下载安装，
  echo 安装时勾选 Add Python to PATH，然后再双击 安装.bat。
  pause
  exit /b 1
)
if not exist "%~dp0venv\Scripts\python.exe" (
  echo 正在创建 venv ...
  %PY% -m venv venv
  if errorlevel 1 ( echo venv 创建失败 & pause & exit /b 1 )
)
"%~dp0venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo 依赖安装失败 & pause & exit /b 1 )
"%~dp0venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 ( echo 浏览器安装失败 & pause & exit /b 1 )
echo.
echo 安装完成。现在可以双击 开始运行.bat（跑一圈）或 循环运行.bat（连续跑）。
pause
