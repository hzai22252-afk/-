@echo off
title 一键升级 - 会员管理-禁用-可用版
cd /d "%~dp0"
echo.
echo ============================================================
echo  一键升级：从 GitHub 下载最新版，只换代码文件
echo  不会动你的 config.json、sites.txt、登录信息、日志
echo  旧版会先备份到本文件夹里的 _bak_日期时间 文件夹
echo ============================================================
echo.
echo  【重要】请先把正在运行的脚本窗口关掉，或双击 停止.bat
echo  确认已经关掉了，按任意键继续。不想升级就直接关闭本窗口。
pause >nul
echo.
set "PYX="
if exist "%~dp0venv\Scripts\python.exe" set PYX="%~dp0venv\Scripts\python.exe"
if not defined PYX ( where py >nul 2>nul && set "PYX=py -3" )
if not defined PYX ( where python >nul 2>nul && set "PYX=python" )
if not defined PYX goto nopython
where curl.exe >nul 2>nul
if errorlevel 1 goto nocurl
set "ZIP=%TEMP%\apex-update-main.zip"
if exist "%ZIP%" del /f /q "%ZIP%"
echo 正在从 GitHub 下载最新版，请稍等 ...
curl.exe -L -f -sS --connect-timeout 20 --max-time 300 --retry 2 -o "%ZIP%" "https://github.com/hzai22252-afk/-/archive/refs/heads/main.zip"
if errorlevel 1 goto dlfail
if not exist "%ZIP%" goto dlfail
echo 下载完成，开始升级 ...
echo.
%PYX% "%~dp0upgrade_helper.py" --zip "%ZIP%"
set "RC=%ERRORLEVEL%"
del /f /q "%ZIP%" >nul 2>nul
echo.
if "%RC%"=="0" goto ok
echo ************ 升级没有成功，错误码 %RC% ************
echo 上面有原因。如果已经备份，旧版在 _bak_日期时间 文件夹里，可以手动拷回来。
goto end
:ok
echo 升级流程结束。现在可以重新双击 开始运行.bat 或 循环运行.bat 了。
goto end
:nopython
echo 没有找到 Python，没法升级。请先双击 安装.bat 把环境装好。没有改动任何文件。
goto end
:nocurl
echo 没有找到 curl.exe，需要 Windows 10 或 11。没有改动任何文件。
goto end
:dlfail
echo 下载失败了，可能是网络不通或者连不上 GitHub，请检查网络后重试。没有改动任何文件。
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
:end
echo.
pause
