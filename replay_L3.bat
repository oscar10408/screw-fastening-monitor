@echo off
REM Replay downloaded Line 3 CSVs on this computer (see run_line3_replay.py).
REM Then open the address shown in the window. Add &time=14:30 to see the TV at that moment.
REM Edit the five folders below. Leave a value empty (set COBOT3=) to skip that machine.
set "SCREW1=C:\path\to\Line3\Screw1\CSVFile"
set "SCREW2=C:\path\to\Line3\Screw2\CSVFile"
set "COBOT1=C:\path\to\Line3\Cobot1\CSVFile"
set "COBOT2=C:\path\to\Line3\Cobot2\CSVFile"
set "COBOT3=C:\path\to\Line3\Cobot3\CSVFile"
REM Optional: pretend the dashboard went live on this day (bit history start).
set "BIT_START=2026-09-01"

title L3 Replay
cd /d "%~dp0"
set ARGS=
if defined SCREW1 set ARGS=%ARGS% --screw1 "%SCREW1%"
if defined SCREW2 set ARGS=%ARGS% --screw2 "%SCREW2%"
if defined COBOT1 set ARGS=%ARGS% --cobot1 "%COBOT1%"
if defined COBOT2 set ARGS=%ARGS% --cobot2 "%COBOT2%"
if defined COBOT3 set ARGS=%ARGS% --cobot3 "%COBOT3%"
if defined BIT_START set ARGS=%ARGS% --bit-start %BIT_START%
python run_line3_replay.py %ARGS%
pause
