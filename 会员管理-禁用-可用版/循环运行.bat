@echo off
title 会员管理 同号禁用：循环运行（真禁用）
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
set APEX_NONINTERACTIVE=1
echo.
echo 开始循环运行 会员管理 同号禁用（IP和设备页，站点见 sites.txt）。
echo 这是【实禁版】：符合规则的账号会被真的禁用（config.json 里 live_ban=true）。
echo 只想看不想禁：先关掉本窗口，改用 只看模式.bat。
echo 要停：双击 停止.bat，脚本做完当前这一步就停。
echo 哪个站要登录，请你自己在弹出的浏览器窗口里登录，脚本最多等 10 分钟。
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --loop
echo.
echo 退出码：%ERRORLEVEL%
echo 运行结束，按任意键关闭窗口。
pause
