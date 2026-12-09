@echo off
title APEX ban stop
echo stop> "%~dp0stop.txt"
echo Stop signal written to %~dp0stop.txt
echo The ban script will stop after the current step.
echo Press any key to close this window.
pause
