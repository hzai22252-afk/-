@echo off
title s7p自动审核 - 停止
echo stop> "%~dp0stop.txt"
echo 已写入停止信号 %~dp0stop.txt
echo 循环会在做完当前这一步后停下。
echo 按任意键关闭窗口。
pause
