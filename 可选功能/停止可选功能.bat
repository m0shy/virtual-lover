@chcp 936 >nul
@echo off
setlocal DisableDelayedExpansion
echo [X] 如仍在运行旧版可选程序，请在原窗口正常退出。此入口不按端口或 PID 杀进程。
exit /b 1
exit /b %ERRORLEVEL%
