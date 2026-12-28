@echo off
rem Stops the backend (port 8000), frontend (port 5173) and any WhatsApp bot or HSE watcher process.
powershell -NoProfile -Command ^
  "Stop-ScheduledTask -TaskName 'NETKOM Attendance Portal' -ErrorAction SilentlyContinue;" ^
  "$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and ($_.CommandLine -match 'uvicorn app\.main:app' -or $_.CommandLine -match ' -m bot' -or $_.CommandLine -match ' -m hse_watcher' -or $_.CommandLine -match 'vite' -or $_.CommandLine -match 'server_watchdog\.ps1') };" ^
  "foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "foreach ($port in 8000,5173) { Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue } };" ^
  "Start-Sleep -Seconds 2;" ^
  "$left = @(Get-NetTCPConnection -LocalPort 8000,5173 -State Listen -ErrorAction SilentlyContinue).Count;" ^
  "if ($left) { Write-Host 'WARNING: something is still listening on port 8000 or 5173' } else { Write-Host 'Stopped.' }"
taskkill /FI "WINDOWTITLE eq NETKOM Backend*" /T /F >nul 2>nul
taskkill /FI "WINDOWTITLE eq NETKOM Frontend*" /T /F >nul 2>nul
