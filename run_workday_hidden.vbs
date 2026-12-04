' Starts run_workday.bat with NO window, so closing a popup can never stop the check.
' folder = the folder this .vbs file is in, so it works wherever the project folder lives.
' 0 = hidden window, True = wait until the check finishes.
folder = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
CreateObject("WScript.Shell").Run """" & folder & "\run_workday.bat""", 0, True
