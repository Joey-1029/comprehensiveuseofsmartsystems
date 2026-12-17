@echo off
setlocal
set DIST=Ubuntu-2604
wsl.exe -d %DIST% -- pkill -f "web.py serve"
timeout /t 2 /nobreak >nul