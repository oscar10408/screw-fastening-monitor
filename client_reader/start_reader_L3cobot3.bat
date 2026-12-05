@echo off
rem Start the Line 3 Cobot3 CSV reader. Keep this .bat next to client_reader_L3cobot3.py
cd /d "%~dp0"
start "client_reader_L3cobot3" cmd /k python client_reader_L3cobot3.py
timeout /t 2 /nobreak >nul
