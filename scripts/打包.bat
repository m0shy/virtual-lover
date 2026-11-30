@chcp 936 >nul
@echo off
setlocal DisableDelayedExpansion
py -3 "%~dp0build_release.py"
exit /b %ERRORLEVEL%
