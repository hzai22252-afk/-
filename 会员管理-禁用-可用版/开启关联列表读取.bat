@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" set_flag.py related_read_calibrated=true
echo 关联列表读取已开启（只读）。
echo 如果正在循环运行，请先 停止.bat，再重新开始，设置才会生效。
pause
