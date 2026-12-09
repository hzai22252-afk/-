@echo off
title 校准禁用弹窗（不会真禁）
cd /d "%~dp0"
if exist stop.txt del /f /q stop.txt
echo.
echo 校准：找到第一个该禁的组，勾上，点批量禁用，记下确认框，然后点【取消】。
echo 不会真的禁用任何账号。
echo.
"%~dp0venv\Scripts\python.exe" -u apex_ban.py --calibrate-ban
echo.
echo 退出码：%ERRORLEVEL%
echo 按任意键关闭窗口。
pause
