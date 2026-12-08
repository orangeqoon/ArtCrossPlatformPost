Set FSO = CreateObject("Scripting.FileSystemObject")
ScriptDir = FSO.GetParentFolderName(WScript.ScriptFullName)
RootDir = FSO.GetParentFolderName(FSO.GetParentFolderName(ScriptDir))
PythonExe = FSO.BuildPath(RootDir, ".venv\Scripts\python.exe")

Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = ScriptDir
WshShell.Run """" & PythonExe & """ main.py", 0, False
