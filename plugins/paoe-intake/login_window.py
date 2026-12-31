"""Identify the dedicated Windows browser under the collection lock.

The launcher can exit before its browser. Match the exact profile argument
and the browser process, never a renderer or the default browser.
"""
import os
from pathlib import Path
import subprocess

BUSY = '小红书专窗被占用，请关闭专用窗口后重试'
NOT_READY = '小红书专窗未就绪，请稍后再试'
MARKER = '--paoe-intake-background'

_QUERY = r"""
$ErrorActionPreference='Stop'
$dir=[regex]::Escape($env:PAOE_WINDOW_PROFILE)
$arg='(?:^|\s)(?:"--user-data-dir='+$dir+'"|--user-data-dir=(?:"'+$dir+'"|'+$dir+'))(?:\s|$)'
$found=@(Get-CimInstance Win32_Process -Filter "Name='msedge.exe' OR Name='chrome.exe'" |
    Where-Object {
        $_.ExecutablePath -eq $env:PAOE_WINDOW_EXE -and
        $_.CommandLine -notmatch '(?:^|\s)--type=' -and
        $_.CommandLine -match $arg
    })
if (!$found.Count) { 'absent'; exit }
if ($found.Count -ne 1) { 'busy'; exit }
$b=$found[0]
$proc=Get-Process -Id $b.ProcessId -ErrorAction SilentlyContinue
if (!$proc) { 'absent'; exit }
if ($proc.MainWindowHandle -ne 0) { 'visible'; exit }
if ($b.CommandLine -notmatch '(?:^|\s)--headless=new(?:\s|$)') { 'busy'; exit }
if ($b.CommandLine -notmatch '(?:^|\s)--paoe-intake-background(?:\s|$)') {
    # Older builds have no marker. Require the original exact launch tail
    # and a departed parent before considering this an orphan.
    if (!$b.CommandLine.Replace(' --edge-skip-compat-layer-relaunch','').EndsWith($env:PAOE_WINDOW_LEGACY) -or
        (Get-Process -Id $b.ParentProcessId -ErrorAction SilentlyContinue)) { 'busy'; exit }
}
$port=[int]$env:PAOE_WINDOW_PORT
if ($port) {
    $listen="^\s*TCP\s+127\.0\.0\.1:$port\s+0\.0\.0\.0:0\s+\S+\s+$($b.ProcessId)\s*$"
    if (& "$env:SystemRoot\System32\netstat.exe" -ano -p tcp | Select-String $listen -Quiet) {
        'owned'; exit
    }
}
'busy'
"""


def state(exe, profile, url, port=0):
    shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    env = dict(os.environ, PAOE_WINDOW_EXE=str(exe), PAOE_WINDOW_PROFILE=str(profile),
               PAOE_WINDOW_PORT=str(port), PAOE_WINDOW_LEGACY='--remote-debugging-port=0 '
               '--no-first-run --no-default-browser-check --headless=new '+url)
    try:
        result = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-Command', _QUERY],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                check=True, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(NOT_READY) from exc
    return result.stdout.decode('ascii').strip()
