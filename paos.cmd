@echo off
@setlocal EnableDelayedExpansion
@set "PAOS_BATCH_INPUT=!cmdcmdline!"
@setlocal DisableDelayedExpansion
python -B -X utf8 "%~dp0Core\code\paoe\scripts\paos.py" %*
