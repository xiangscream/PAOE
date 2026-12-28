@echo off
setlocal DisableDelayedExpansion
rem Keep the caller's current directory for relative --ids-file paths.
set "cli=%~dp0plugins\paoe-intake\cli.py"
if not exist "%cli%" (
    echo PAOE Intake is not installed in this desktop folder. 1>&2
    exit /b 2
)
"%~dp0app\paoe-core\python\python.exe" -B -X utf8 "%cli%" --live %*
exit /b %errorlevel%
