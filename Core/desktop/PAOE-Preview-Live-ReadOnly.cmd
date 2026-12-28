@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
start "" "app\paoe-core\python\pythonw.exe" -B -X utf8 "app\paoe_launcher.py" --preview-live
set "result=%errorlevel%"
popd
exit /b %result%
