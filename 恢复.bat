@chcp 936 >nul
@echo off
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -File "%~dp0scripts\stack.ps1" -Action Restore
exit /b %ERRORLEVEL%
