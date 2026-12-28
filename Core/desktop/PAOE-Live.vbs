Option Explicit
' The live shortcut targets the existing workspace. Keep it separate from the demo.
Dim fs, shell
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = fs.GetParentFolderName(WScript.ScriptFullName)
shell.Run "app\paoe-core\python\pythonw.exe -B -X utf8 app\paoe_launcher.py --live", 1, False
