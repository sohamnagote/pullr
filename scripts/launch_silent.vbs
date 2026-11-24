' PeakCut Silent Application Launcher Wrapper
' Runs launch.ps1 completely in background without any flashing console window
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
ScriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
psCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & ScriptDir & "\launch.ps1"""
WshShell.Run psCmd, 0, False
