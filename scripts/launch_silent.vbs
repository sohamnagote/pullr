' PeakCut Silent Application Launcher Wrapper
' Runs PeakCut-Launcher.ps1 in background without any persistent terminal window
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
ScriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
AppDir = fso.GetParentFolderName(ScriptDir)
WshShell.CurrentDirectory = AppDir

psCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & AppDir & "\PeakCut-Launcher.ps1"""
WshShell.Run psCmd, 0, False
