@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
call PAOE.cmd --live %*
set "result=%errorlevel%"
popd
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
