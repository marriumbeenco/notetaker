# Creates "Notetaker" shortcuts on the Desktop and in the Start menu.
# Run again any time (e.g. if a shortcut was deleted or the folder was moved):
#   right-click this file -> "Run with PowerShell"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$launcher = Join-Path $root "launcher.pyw"
$icon = Join-Path $root "static\icon.ico"
$shell = New-Object -ComObject WScript.Shell
$places = @(
  [Environment]::GetFolderPath("Desktop"),
  (Join-Path ([Environment]::GetFolderPath("Programs")) "")
)
foreach ($dir in $places) {
  $lnk = $shell.CreateShortcut((Join-Path $dir "Notetaker.lnk"))
  $lnk.TargetPath = $pythonw
  $lnk.Arguments = "`"$launcher`""
  $lnk.WorkingDirectory = $root
  $lnk.IconLocation = "$icon,0"
  $lnk.Description = "Notetaker - meeting notes in English and Urdu"
  $lnk.Save()
  Write-Output "Created: $(Join-Path $dir 'Notetaker.lnk')"
}
