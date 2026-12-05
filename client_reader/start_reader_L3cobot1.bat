@echo off
rem Start the Line 3 Cobot1 CSV reader. Keep this .bat next to client_reader_L3cobot1.py
cd /d "%~dp0"
start "client_reader_L3cobot1" cmd /k python client_reader_L3cobot1.py
timeout /t 2 /nobreak >nul
