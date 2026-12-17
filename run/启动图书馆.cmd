@echo off
setlocal
rem Edit the two variables below before first use (see run/README.md).
set DIST=Ubuntu-2604
set REPO_WSL=/mnt/c/work/comprehensiveuseofsmartsystems
wsl.exe -d %DIST% -- pkill -f "web.py serve" >nul 2>&1
timeout /t 1 /nobreak >nul
powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'C:\Windows\System32\wsl.exe' -ArgumentList '-d','%DIST%','--','bash','%REPO_WSL%/run/serve-library.sh' -WindowStyle Hidden"
timeout /t 6 /nobreak >nul
start "" http://localhost:5000