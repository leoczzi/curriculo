Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "cmd /c """ & "D:\sistema_envio_curriculo\run.bat" & """", 0, False
Set WshShell = Nothing
