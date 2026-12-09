@echo off
title 自动审核出款 - 只看一圈（不通过 不驳回 不禁用）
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
set APEX_SUBMIT_CONFIRM=
echo.
echo 只看模式（试运行）：只读表、只打印每一单会怎么判，
echo 绝不勾选，绝不通过，绝不驳回，绝不禁用。
echo 会弹出浏览器窗口。出现登录页请你自己登录，登录好回到这里按回车。
echo 汇报：桌面上的 APEX审核报告.txt，另外看 logs 文件夹。
echo.
"%~dp0venv\Scripts\python.exe" -u apex_review.py --once
echo.
echo 退出码：%ERRORLEVEL%
echo 已结束。按任意键关闭窗口。
pause
