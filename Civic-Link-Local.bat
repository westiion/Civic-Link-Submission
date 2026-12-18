@echo off
setlocal
cd /d "%~dp0"
if not exist "server\runtime\python.exe" (
 echo This is the source checkout. Download and extract the full Windows ZIP:
 echo https://github.com/westiion/Civic-Link-Submission/releases/download/v1.0.0/Civic-Link-Windows-x64.zip
 echo See README.md for instructions.
 pause
 exit /b 1
)
"server\runtime\python.exe" -B -X utf8 "scripts\run_kiosk.py" %*
if errorlevel 1 (
 echo Setup or launch failed. See README.md.
 pause
 exit /b 1
)
exit /b 0
