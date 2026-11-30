@chcp 936 >nul
@echo off
setlocal DisableDelayedExpansion
echo [X] 请先启动 Docker Desktop，再运行安装或启动入口。
exit /b 1
exit /b %ERRORLEVEL%
