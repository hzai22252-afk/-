@echo off
title s7p自动审核 - 只看一圈
cd /d "%~dp0"
if not exist "%~dp0venv\Scripts\python.exe" (
  echo 还没安装，先自动运行 安装.bat ...
  call "%~dp0安装.bat"
)
if not exist "%~dp0venv\Scripts\python.exe" (
  echo 安装没成功，先解决安装问题再运行。
  pause
  exit /b 1
)
if exist stop.txt del /f /q stop.txt
echo.
echo 只看模式：只读表、只打印每单该怎么处理，不勾选、不点任何批量按钮。
echo.
"%~dp0venv\Scripts\python.exe" -u s7p_review.py --dry-run
echo.
echo 退出码：%ERRORLEVEL%
echo 已结束。按任意键关闭窗口。
pause
