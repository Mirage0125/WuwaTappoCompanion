Option Explicit

Dim shell, fso, scriptPath, command, result, argument, extraArguments
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
shell.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)

scriptPath = fso.BuildPath(fso.GetParentFolderName(WScript.ScriptFullName), "wuwa_tappo_companion.py")
If Not fso.FileExists(scriptPath) Then
    MsgBox "Не найден файл wuwa_tappo_companion.py." & vbCrLf & _
           "Распакуй архив полностью и запусти Start.vbs из папки приложения.", _
           vbCritical, "Wuwa Tappo Companion"
    WScript.Quit 1
End If

' Preserve launcher arguments so the app can confirm when Windows autostart reached main().
For Each argument In WScript.Arguments
    extraArguments = extraArguments & " " & Chr(34) & Replace(CStr(argument), Chr(34), Chr(34) & Chr(34)) & Chr(34)
Next

' Python Launcher for Windows provides pyw.exe, which starts Python without a console.
command = "pyw.exe -3 " & Chr(34) & scriptPath & Chr(34) & extraArguments
On Error Resume Next
result = shell.Run(command, 0, False)
If Err.Number <> 0 Then
    Err.Clear
    command = "pythonw.exe " & Chr(34) & scriptPath & Chr(34) & extraArguments
    result = shell.Run(command, 0, False)
    If Err.Number <> 0 Then
        MsgBox "Не удалось найти pyw.exe или pythonw.exe." & vbCrLf & _
               "Установи Python 3.10+ с сайта python.org либо запусти Start.bat, " & _
               "чтобы увидеть подробности.", _
               vbExclamation, "Wuwa Tappo Companion"
        WScript.Quit 1
    End If
End If
On Error GoTo 0
