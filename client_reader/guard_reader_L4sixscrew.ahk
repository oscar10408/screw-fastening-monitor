#Requires AutoHotkey v2.0
#SingleInstance Force
SetWorkingDir A_ScriptDir
Persistent

; ==========================================================
; guard_reader_L4sixscrew.ahk  —  keeps the Line 4 Six Screws CSV reader alive
; (runs on <Six Screws IP>, same folder as client_reader_L4sixscrew.py)
;
; Replaces start_reader_L4sixscrew.bat:
;   - Reader runs in a HIDDEN window, so nobody can close it by accident
;     (and nobody can click in the console and freeze it with QuickEdit).
;   - Process watchdog: if python is gone (closed / killed / crashed),
;     it is started again within ~2 s.
;   - Reader output -> logs\client_reader_L4sixscrew.log
;     Every start/restart -> logs\guard_client_reader_L4sixscrew.log (with time and reason)
;
; Tray icon menu: open logs / restart reader now / stop reader and exit guard.
; Ctrl+Alt+Q: stop the reader and exit this guard (asks first).
; Ctrl+Alt+Shift+Q: exit this guard only (the reader keeps running).
; ==========================================================

; ==================== CONFIG ====================
global ReaderName      := "client_reader_L4sixscrew"
global ReaderScript    := A_ScriptDir "\" ReaderName ".py"
global PythonExe       := "python"          ; or full path, e.g. "C:\Python312\python.exe"
global ReaderPort      := 9101

global ProcessCheckMs  := 2000              ; how often to check that python is running
global MinRestartGapMs := 10000             ; never start twice within this time
global LogMaxBytes     := 5 * 1024 * 1024   ; rotate logs above 5 MB
; ================================================

global LogDir    := A_ScriptDir "\logs"
global ReaderLog := LogDir "\" ReaderName ".log"
global GuardLog  := LogDir "\guard_" ReaderName ".log"

global LastLaunchTick := 0
global IsLaunching    := false


; ==========================================================
; Logging
; ==========================================================

RotateLog(path) {
    global LogMaxBytes
    try {
        if FileExist(path) && FileGetSize(path) > LogMaxBytes
            FileMove(path, path ".old", true)
    }
}

WriteGuardLog(msg) {
    global GuardLog
    try FileAppend(FormatTime(, "yyyy-MM-dd HH:mm:ss") "  " msg "`n", GuardLog, "UTF-8")
}


; ==========================================================
; Reader process
; ==========================================================

; Array of PIDs of python running this reader script.
; Returns -1 if WMI fails (treated as "running" so we never start duplicates).
GetReaderPIDs() {
    global ReaderName
    pids := []
    scriptFile := ReaderName ".py"
    try {
        for p in ComObjGet("winmgmts:").ExecQuery(
            "SELECT ProcessId, CommandLine FROM Win32_Process "
            . "WHERE Name = 'python.exe' OR Name = 'pythonw.exe'"
        ) {
            cl := p.CommandLine
            if (cl != "" && InStr(cl, scriptFile))
                pids.Push(p.ProcessId)
        }
    } catch {
        return -1
    }
    return pids
}

LaunchReader(reason) {
    global IsLaunching, LastLaunchTick
    global PythonExe, ReaderScript, ReaderLog, MinRestartGapMs

    if IsLaunching
        return
    if (LastLaunchTick && A_TickCount - LastLaunchTick < MinRestartGapMs)
        return

    IsLaunching := true
    RotateLog(ReaderLog)
    WriteGuardLog("START reader (" reason ")")

    ; cmd /c ""python" -u "script.py" >> "log" 2>&1"   (hidden window)
    cmd := A_ComSpec ' /c ""' PythonExe '" -u "' ReaderScript '" >> "' ReaderLog '" 2>&1"'
    try {
        Run(cmd, A_ScriptDir, "Hide")
    } catch as e {
        WriteGuardLog("START FAILED: " e.Message)
        TrayTip(e.Message, "Reader start failed", 3)
    }

    LastLaunchTick := A_TickCount
    IsLaunching := false
}

KillReader() {
    pids := GetReaderPIDs()
    if !IsObject(pids)
        return
    for pid in pids {
        WriteGuardLog("KILL reader pid " pid)
        try RunWait('taskkill /PID ' pid ' /T /F', , "Hide")
    }
    Sleep(1000)   ; let Windows release the port
}


; ==========================================================
; Watchdog
; ==========================================================

ProcessCheck() {
    global IsLaunching
    if IsLaunching
        return
    pids := GetReaderPIDs()
    if !IsObject(pids)
        return
    if pids.Length = 0
        LaunchReader("process not running")
}


; ==========================================================
; Tray menu
; ==========================================================

OpenReaderLog(*) {
    global ReaderLog
    try Run('notepad.exe "' ReaderLog '"')
}

OpenGuardLog(*) {
    global GuardLog
    try Run('notepad.exe "' GuardLog '"')
}

ManualRestart(*) {
    global LastLaunchTick
    WriteGuardLog("manual restart from tray")
    KillReader()
    LastLaunchTick := 0
    LaunchReader("manual restart")
}

StopAll(*) {
    SetTimer(ProcessCheck, 0)           ; stop the watchdog first, or it restarts the reader
    WriteGuardLog("stop reader + exit guard")
    KillReader()
    ExitApp
}

ConfirmStopAll(*) {
    global ReaderName
    if MsgBox("Stop " ReaderName " (dashboard will get no data) and exit the guard?",
              "Reader guard", "YesNo Icon! Default2") = "Yes"
        StopAll()
}

A_IconTip := "Guard: " ReaderName " (port " ReaderPort ")"
A_TrayMenu.Delete()                     ; no plain "Exit" in the tray menu
A_TrayMenu.Add("Open reader log", OpenReaderLog)
A_TrayMenu.Add("Open guard log", OpenGuardLog)
A_TrayMenu.Add()
A_TrayMenu.Add("Restart reader now", ManualRestart)
A_TrayMenu.Add()
A_TrayMenu.Add("Stop reader and exit guard...", ConfirmStopAll)


; ==========================================================
; Startup
; ==========================================================

if !FileExist(ReaderScript) {
    MsgBox("Cannot find " ReaderScript "`nPut this .ahk in the same folder as the reader.", "Reader guard", 16)
    ExitApp
}

try DirCreate(LogDir)
RotateLog(GuardLog)
EnvSet("PYTHONIOENCODING", "utf-8")
WriteGuardLog("guard started")

ProcessCheck()                          ; start now if not already running
SetTimer(ProcessCheck, ProcessCheckMs)


; ==========================================================
; Hotkeys
;   Ctrl + Alt + Q          stop the reader AND exit the guard (asks first)
;   Ctrl + Alt + Shift + Q  exit the guard only (reader keeps running)
; ==========================================================

^!q::ConfirmStopAll()

^!+q:: {
    WriteGuardLog("guard exited (Ctrl+Alt+Shift+Q), reader left running")
    ExitApp
}
