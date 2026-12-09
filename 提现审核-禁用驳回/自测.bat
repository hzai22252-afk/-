@echo off
cd /d "%~dp0"
"%~dp0venv\Scripts\python.exe" -m unittest discover -s tests -v
pause
