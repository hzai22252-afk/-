@echo off
title 停止同号禁用
echo stop> "%~dp0stop.txt"
echo 已写入停止信号：%~dp0stop.txt
echo 脚本做完当前这一步就会停下，不会弄坏正在提交的单。
echo 按任意键关闭窗口。
pause
