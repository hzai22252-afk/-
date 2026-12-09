@echo off
title 会员管理 同号禁用：只看一圈（绝不禁用）
cd /d "%~dp0"
if not exist "%~dp0venv\Scripts\python.exe" (
  echo 还没有安装环境，先自动运行 安装.bat ...
  call "%~dp0安装.bat"
)
if not exist "%~dp0venv\Scripts\python.exe" (
  echo 安装没有成功，请先解决安装问题再运行。
  pause
  exit /b 1
)
if exist stop.txt del /f /q stop.txt
echo.
echo 只看一圈：什么都不会禁用（强制只读）。
echo 会弹出一个浏览器窗口。如果显示登录页，请你自己在那个窗口里登录。
echo 登录好以后回到这里按回车。
echo 报告：桌面上的 APEX7x同号禁用报告（.txt 和 .html），另外看 logs 文件夹。
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --once --readonly
echo.
echo 退出码：%ERRORLEVEL%
echo 运行结束，按任意键关闭窗口。
pause
