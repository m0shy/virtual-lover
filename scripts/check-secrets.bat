@chcp 936 >nul
@echo off
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -File "%~dp0check-secrets.ps1"
exit /b %ERRORLEVEL%
