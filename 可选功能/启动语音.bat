@chcp 936 >nul
@echo off
setlocal DisableDelayedExpansion
echo [X] 本地语音启动已停用，需先核验程序和权重。
exit /b 1
exit /b %ERRORLEVEL%
