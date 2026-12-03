# Ярлык «SMENA <версия>» с иконкой-глазом рядом с .bat (у .bat своей иконки быть не может — ставится ярлык)
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$bat = Get-ChildItem -LiteralPath $root -Filter "SMENA *.bat" | Select-Object -First 1
$name = [IO.Path]::GetFileNameWithoutExtension($bat.Name)
$sh = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $root "$name.lnk"))
$sh.TargetPath = $bat.FullName
$sh.WorkingDirectory = $root
$sh.IconLocation = (Join-Path $root "packaging\icons\smena_eye.ico") + ",0"
$sh.WindowStyle = 7
$sh.Description = "SMENA — живой визуал из фотографий под музыку"
$sh.Save()
"ярлык: $name.lnk"
