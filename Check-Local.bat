@echo off
setlocal
cd /d "%~dp0"
echo Checking the local search engine. No AI service will be called.
call Civic-Link-Local.bat --check-runtime
if errorlevel 1 exit /b 1
echo PASS - TLS, hybrid search, reranking and graph lookup.
pause
