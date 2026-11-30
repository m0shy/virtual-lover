@chcp 936 >nul
@echo off
setlocal DisableDelayedExpansion
echo [X] 本机模型启动已停用，需先核验程序和模型。
exit /b 1
exit /b %ERRORLEVEL%
