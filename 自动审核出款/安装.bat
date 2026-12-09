@echo off
title 自动审核出款 - 一键安装
cd /d "%~dp0"
echo.
echo === 一键安装：Python 环境 + 依赖包 + Chromium 浏览器 ===
echo.
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo 没找到 Python 3.9 或更新版本。请到 https://www.python.org/downloads/ 下载安装，
  echo 安装时一定要勾上 Add Python to PATH，装好后再双击 安装.bat。
  pause
  exit /b 1
)
if not exist "%~dp0venv\Scripts\python.exe" (
  echo 正在创建 venv 环境 ...
  %PY% -m venv venv
  if errorlevel 1 ( echo 创建 venv 失败 & pause & exit /b 1 )
)
"%~dp0venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo 依赖包安装失败 & pause & exit /b 1 )
"%~dp0venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 ( echo 浏览器安装失败 & pause & exit /b 1 )
echo.
echo 安装完成。现在可以双击 开始运行.bat 真审核一圈 或 只看模式.bat 只看不动。
pause
