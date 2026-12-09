@echo off
title 会员管理 同号禁用：跑一圈（真禁用）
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
echo ============================================================
echo  这是【实禁版】：这一圈会真的禁用符合规则的账号，
echo  而且没有二次确认。只想看不想禁：双击 只看模式.bat
echo ============================================================
echo 会弹出一个浏览器窗口。如果显示登录页，请你自己在那个窗口里登录
echo （脚本不会输入账号密码，窗口会记住登录）。
echo 登录好以后回到这里按回车。
echo 报告：桌面上的 APEX7x同号禁用报告（.txt 和 .html），另外看 logs 文件夹。
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --once
echo.
echo 退出码：%ERRORLEVEL%
echo 运行结束，按任意键关闭窗口。
pause
