@echo off
title 自动审核出款 - 真审核一圈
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
set APEX_SUBMIT_CONFIRM=YES
echo.
echo ============================================================
echo  真审核版：这一圈会真的 批量通过 放行好单，
echo  真的 批量拒绝 驳回坏单（倍数固定 2.00），
echo  命中黑名单站点和渠道的账号，会真的 批量禁用 并 2 倍驳回。
echo  只想看不想动，请改用 只看模式.bat
echo ============================================================
echo 会弹出浏览器窗口。哪个站出现登录页，请你自己在窗口里登录，
echo 脚本不会输入你的账号和密码。登录好后回到这个黑窗口按回车继续。
echo 要审哪些站：改 config.json 里的 sites，或先只审一个站做测试。
echo 汇报：桌面上的 APEX审核报告.txt，另外看 logs 文件夹。
echo 绝不点 没收 和 封号。
echo.
"%~dp0venv\Scripts\python.exe" -u apex_review.py --submit --once
echo.
echo 退出码：%ERRORLEVEL%
echo 已结束。按任意键关闭窗口。
pause
