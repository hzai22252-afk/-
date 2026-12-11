@echo off
title s7p自动审核 - 真审核循环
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
echo ============================================================
echo  真审核循环版：一圈接一圈，每圈之间等 config.json 里的
echo  loop_interval_s 秒（默认 60）。会真的点
echo  批量没收、批量锁定、批量通过。
echo  要停：双击 停止.bat，这一步做完就停。
echo ============================================================
echo 日志在 logs 文件夹。
echo.
:again
"%~dp0venv\Scripts\python.exe" -u s7p_review.py --loop
set "RC=%ERRORLEVEL%"
if "%RC%"=="3" if not exist stop.txt (
  echo 浏览器卡死了，10 秒后自动重新打开继续审 ...
  timeout /t 10 /nobreak >nul
  goto again
)
echo.
echo 退出码：%RC%
echo 已结束。按任意键关闭窗口。
pause
