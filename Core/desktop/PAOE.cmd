@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
"app\paoe-core\python\python.exe" -B -X utf8 "app\paoe_launcher.py" %*
set "result=%errorlevel%"
popd
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
