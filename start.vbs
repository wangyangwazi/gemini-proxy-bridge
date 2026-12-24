Option Explicit

Dim fso, sh, appDir, scriptPath, pyExe

Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
scriptPath = appDir & "\bridge.py"

Function FindPythonW()
    Dim candidates, p, pyDir, folder, exePath
    candidates = Array("pyw.exe", "pythonw.exe")
    For Each p In candidates
        If sh.Run("cmd /c where " & p & " >nul 2>&1", 0, True) = 0 Then
            FindPythonW = p
            Exit Function
        End If
    Next

    pyDir = sh.ExpandEnvironmentStrings("%LocalAppData%\Programs\Python")
    If fso.FolderExists(pyDir) Then
        For Each folder In fso.GetFolder(pyDir).SubFolders
            exePath = folder.Path & "\pythonw.exe"
            If fso.FileExists(exePath) Then
                FindPythonW = """" & exePath & """"
                Exit Function
            End If
        Next
    End If

    FindPythonW = ""
End Function

pyExe = FindPythonW()
If pyExe = "" Then
    MsgBox "Python 3.10+ (pythonw.exe / pyw.exe) not found." & vbCrLf & _
           "Please install Python from python.org and add it to PATH.", _
           vbCritical, "GeminiProxyBridge"
    WScript.Quit 1
End If

sh.CurrentDirectory = appDir
sh.Run pyExe & " """ & scriptPath & """", 0, False
