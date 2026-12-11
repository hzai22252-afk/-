@echo off
title s7p自动审核 - 一键安装
cd /d "%~dp0"
echo.
echo === 一键安装：Python 环境 + 依赖包 + Chromium 浏览器 ===
echo.
set "PYINST=%~dp0python-3.12.10-amd64.exe"
set "PYLOCAL=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
call :findpy
if defined PY goto havepy
if not exist "%PYINST%" goto nopy
echo 这台电脑没有装 Python，正在自动安装 Python 3.12，大约 1 到 3 分钟，请耐心等待 ...
"%PYINST%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
call :findpy
if defined PY goto havepy
:nopy
echo 没找到可用的 Python 3.9 或更新版本，自动安装也没成功。
echo 请双击本文件夹里的 python-3.12.10-amd64.exe 手动安装，
echo 安装第一个界面一定要勾上 Add python.exe to PATH，装好后再双击 安装.bat。
pause
exit /b 1
:havepy
echo 使用的 Python：%PY%
if exist "%~dp0venv\Scripts\python.exe" goto venvok
echo 正在创建 venv 环境 ...
%PY% -m venv venv
if errorlevel 1 goto venvfail
:venvok
"%~dp0venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo 依赖包安装失败 & pause & exit /b 1 )
"%~dp0venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 ( echo 浏览器安装失败 & pause & exit /b 1 )
echo.
echo 安装完成。先在 config.json 里填好每个站的账号密码，再双击 开始运行.bat 或 循环运行.bat。
pause
exit /b 0
:venvfail
echo 创建 venv 失败。如果 venv 文件夹是半成品，先把它删掉再双击 安装.bat。
pause
exit /b 1
:findpy
set "PY="
py -3 -c "import venv" >nul 2>nul
if not errorlevel 1 set "PY=py -3" & exit /b 0
python -c "import venv" >nul 2>nul
if not errorlevel 1 set "PY=python" & exit /b 0
if exist "%PYLOCAL%" set "PY="%PYLOCAL%"" & exit /b 0
exit /b 0
