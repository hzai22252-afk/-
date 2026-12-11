@echo off
title s7p自动审核 - 真审核一圈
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
echo  真审核版：只跑一圈，每个站按规则真的点
echo  批量没收、批量锁定、批量通过。
echo  绝不点 批量拒绝、批量拉黑、批量封号、重置、导出。
echo ============================================================
echo 账号密码从 config.json 读。登录不上或卡死的站，这一圈跳过。
echo 日志在 logs 文件夹。
echo.
"%~dp0venv\Scripts\python.exe" -u s7p_review.py
echo.
echo 退出码：%ERRORLEVEL%
echo 已结束。按任意键关闭窗口。
pause
