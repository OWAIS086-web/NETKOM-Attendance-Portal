@echo off
rem Stops the backend (port 8000), frontend (port 5173) and any WhatsApp bot process.
powershell -NoProfile -Command ^
  "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match ' -m bot' -and $_.CommandLine -match 'whatsapp_bot' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "foreach ($p in 8000,5173) { Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue } }"
taskkill /FI "WINDOWTITLE eq NETKOM Backend*" /T /F >nul 2>nul
taskkill /FI "WINDOWTITLE eq NETKOM Frontend*" /T /F >nul 2>nul
echo Stopped.
