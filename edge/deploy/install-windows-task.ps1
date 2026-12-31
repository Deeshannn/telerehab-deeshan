# Windows: starts run-edge.ps1 when you sign in. Run once in PowerShell.
$script = Join-Path $PSScriptRoot "run-edge.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0
Register-ScheduledTask -TaskName "TelerehabEdge" -Action $action -Trigger $trigger -Settings $settings -Force
Start-ScheduledTask -TaskName "TelerehabEdge"
