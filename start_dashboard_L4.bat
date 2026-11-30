@echo off
REM Line 4 dashboard (app.py) - http://<this-pc-ip>:5044/
REM Run this on the dashboard PC. Keep app.py, templates\ and static\ in this folder.
REM Line 5's dashboard uses 5045. To run another dashboard on this PC with a
REM different port, remove "REM" on the next line and change the number.
REM set DASHBOARD_PORT=5044
title L4 Dashboard
cd /d "%~dp0"
python app.py
echo.
echo app.py stopped.
pause
