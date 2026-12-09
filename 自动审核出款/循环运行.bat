@echo off
title 自动审核出款 - 真审核循环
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
set APEX_NONINTERACTIVE=1
set APEX_SUBMIT_CONFIRM=YES
echo.
echo ============================================================
echo  真审核循环版：会一圈接一圈，真的 批量通过、批量拒绝（2.00），
echo  命中黑名单渠道的账号真的 批量禁用 并 2 倍驳回。
echo  要停：双击 停止.bat，这一步做完就停。
echo ============================================================
echo 会弹出浏览器窗口。出现登录页请你自己手动登录，最多等 10 分钟，
echo 登录好脚本自己继续。脚本不会输入你的账号和密码。
echo 汇报：桌面上的 APEX审核报告.txt，另外看 logs 文件夹。
echo 绝不点 没收 和 封号。
echo.
"%~dp0venv\Scripts\python.exe" -u apex_review.py --submit
echo.
echo 退出码：%ERRORLEVEL%
echo 已结束。按任意键关闭窗口。
pause
