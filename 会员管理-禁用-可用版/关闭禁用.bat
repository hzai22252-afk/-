@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" set_flag.py live_ban=false
echo 禁用已关闭（只看模式）。
echo 如果正在循环运行，请先 停止.bat，再重新开始，设置才会生效。
pause
