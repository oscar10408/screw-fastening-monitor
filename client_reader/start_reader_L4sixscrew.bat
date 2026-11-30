@echo off
rem Start the Line 4 Six Screws CSV reader. Keep this .bat next to client_reader_L4sixscrew.py
cd /d "%~dp0"
start "client_reader_L4sixscrew" cmd /k python client_reader_L4sixscrew.py
timeout /t 2 /nobreak >nul
