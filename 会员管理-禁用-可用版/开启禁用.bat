@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" set_flag.py live_ban=true ban_calibrated=true related_read_calibrated=true
echo 禁用已开启（会真禁）。
echo 如果正在循环运行，请先 停止.bat，再重新开始，设置才会生效。
pause
