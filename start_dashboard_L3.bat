@echo off
REM Line 3 dashboard (app.py) - http://<this-pc-ip>:5053/
REM Run this on the dashboard PC. Keep app.py, templates\ and static\ in this folder.
REM To run on a different port, remove "REM" on the next line and change the number.
REM set DASHBOARD_PORT=5056
title L3 Dashboard
cd /d "%~dp0"
python app.py
echo.
echo app.py stopped.
pause
