@echo off
setlocal
rem Run in the x64 Native Tools Command Prompt for VS 2022. Output stays in the build directory.
cl /nologo /EHsc /std:c++17 /utf-8 /W4 /WX /O2 /Brepro /Zc:lambda /DUNICODE /D_UNICODE /Fe:paoe-gemini.exe "%~dp0main.cpp" ole32.lib oleaut32.lib user32.lib uiautomationcore.lib /link /Brepro
exit /b %errorlevel%
