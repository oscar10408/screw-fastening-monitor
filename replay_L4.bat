@echo off
REM Replay downloaded Line 4 CSVs on this computer (see run_line4_replay.py).
REM Edit the three folders below. Leave a value empty (set SIXSCREW=) to skip that machine.
set "SCREW1=C:\path\to\Line4\Screw1\CSVFile"
set "SCREW2=C:\path\to\Line4\Screw2\CSVFile"
set "SIXSCREW=C:\path\to\Line4\SixScrew\CSVFile"
REM Optional: pretend the dashboard went live on this day (bit history start).
set "BIT_START=2026-06-15"

title L4 Replay
cd /d "%~dp0"
set ARGS=
if defined SCREW1 set ARGS=%ARGS% --screw1 "%SCREW1%"
if defined SCREW2 set ARGS=%ARGS% --screw2 "%SCREW2%"
if defined SIXSCREW set ARGS=%ARGS% --sixscrew "%SIXSCREW%"
if defined BIT_START set ARGS=%ARGS% --bit-start %BIT_START%
python run_line4_replay.py %ARGS%
pause
