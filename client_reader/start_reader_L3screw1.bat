@echo off
rem Start the Line 3 Screw1 CSV reader. Keep this .bat next to client_reader_L3screw1.py
cd /d "%~dp0"
start "client_reader_L3screw1" cmd /k python client_reader_L3screw1.py
timeout /t 2 /nobreak >nul
