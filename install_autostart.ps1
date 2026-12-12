# Start the NETKOM Attendance Portal automatically and keep the PC awake, for 24-hour running.
#
#   powershell -ExecutionPolicy Bypass -File install_autostart.ps1              # install
#   powershell -ExecutionPolicy Bypass -File install_autostart.ps1 -Uninstall   # remove
#
# What it does:
#   1. A Windows scheduled task "NETKOM Attendance Portal" runs server_watchdog.ps1 (hidden) when
#      you log on, and Windows starts it again if it ever ends.
#   2. On mains power, the PC never sleeps or hibernates (the screen may still turn off).
# After a power cut or Windows update reboot, the portal comes back when this user logs on, so
# turn on automatic sign-in for this PC, or use a server/VPS that is always on.
param([switch]$Uninstall)

$name = "NETKOM Attendance Portal"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the scheduled task. (Sleep settings were left as they are.)"
    exit 0
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\server_watchdog.ps1`"" `
    -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Keeps the NETKOM attendance portal and WhatsApp bot running" -Force | Out-Null
Write-Host "Scheduled task '$name' installed (starts at log-on)."

powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
Write-Host "Sleep and hibernate turned off while on mains power."

Start-ScheduledTask -TaskName $name
Write-Host "Started. Portal: http://localhost:8000  (log: backend\data\watchdog.log)"
