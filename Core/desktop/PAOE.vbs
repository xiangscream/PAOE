Option Explicit
' Keep the exact Unicode directory when Explorer starts us from another folder.
Dim fs, shell, folder, python, app, q
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = fs.GetParentFolderName(WScript.ScriptFullName)
python = fs.BuildPath(folder, "app\paoe-core\python\pythonw.exe")
app = fs.BuildPath(folder, "app\paoe_launcher.py")
If Not (fs.FileExists(python) And fs.FileExists(app)) Then
    MsgBox "Extract the entire PAOE-Desktop folder before opening PAOE.", 48, "PAOE"
    WScript.Quit 1
End If
q = Chr(34)
shell.CurrentDirectory = folder
shell.Run q & python & q & " -B -X utf8 " & q & app & q, 1, False
