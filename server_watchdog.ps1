# NETKOM Attendance Portal - always-on mode.
# Runs the portal (API + built web pages) on one port and keeps it running:
#   * restarts the server within seconds if it crashes or stops answering /api/health
#   * the server itself restarts the WhatsApp bot if it stops (within ~1 minute) or stays disconnected
# Start it with run_server.bat, or let install_autostart.ps1 start it at every log-on.
# Stop it with stop_all.bat. Logs: backend\data\watchdog.log and backend\data\server.log

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
$data = if ($env:DATA_DIR) { $env:DATA_DIR } else { Join-Path $root "backend\data" }
New-Item -ItemType Directory -Force $data | Out-Null
$logFile = Join-Path $data "watchdog.log"
function Write-Log($text) {
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $text
    Add-Content -Path $logFile -Value $line -Encoding utf8
    Write-Host $line
}

# ---- settings (set these as Windows environment variables to override) ------------------------
if (-not $env:DEVICE_API_KEY) { $env:DEVICE_API_KEY = "netkom-local-device-key" }
if (-not $env:HR_PASSWORD)    { $env:HR_PASSWORD = "ChangeMe123!" }   # only used when the HR account is first created
$port = if ($env:PORTAL_PORT) { $env:PORTAL_PORT } else { "8000" }
$bind = if ($env:PORTAL_HOST) { $env:PORTAL_HOST } else { "127.0.0.1" }   # 0.0.0.0 = reachable from other PCs
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Log "Backend is not installed yet. Run run_all.bat once first (it installs everything)."
    exit 1
}

# ---- build the web pages when they are missing or older than the source ------------------------
$dist = Join-Path $root "frontend\dist\index.html"
$src = Get-ChildItem (Join-Path $root "frontend\src") -Recurse -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ((-not (Test-Path $dist)) -or ($src -and $src.LastWriteTime -gt (Get-Item $dist).LastWriteTime)) {
    Write-Log "Building the portal pages..."
    Push-Location (Join-Path $root "frontend")
    if (-not (Test-Path "node_modules")) { & npm install --no-audit --no-fund 2>&1 | Out-Null }
    & npm run build 2>&1 | Out-Null
    Pop-Location
    if (-not (Test-Path $dist)) { Write-Log "WARNING: portal build failed; the API still runs (pages at :5173 need run_all.bat)." }
}

function Stop-Tree($procId) {
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$procId" -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Tree $_.ProcessId }
    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
}

function Test-Health {
    try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 "http://127.0.0.1:$port/api/health").StatusCode -eq 200 }
    catch { return $false }
}

# ---- keep it running ---------------------------------------------------------------------------
$restarts = 0
while ($true) {
    $busy = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($busy) {
        Write-Log "Port $port is in use (an old server?). Stopping it."
        $busy | ForEach-Object { Stop-Tree $_.OwningProcess }
        Start-Sleep -Seconds 3
    }
    Write-Log "Starting server on http://${bind}:$port"
    $proc = Start-Process -FilePath $python -WorkingDirectory (Join-Path $root "backend") -WindowStyle Hidden -PassThru `
        -ArgumentList "-m", "uvicorn", "app.main:app", "--host", $bind, "--port", $port `
        -RedirectStandardOutput (Join-Path $data "server.log") -RedirectStandardError (Join-Path $data "server.err.log")
    $started = Get-Date
    $failed = 0
    $tick = 0
    while (-not $proc.HasExited) {
        Start-Sleep -Seconds 5                                            # notice a crash within 5 s
        $tick++
        if ($proc.HasExited) { break }
        if ($tick % 6 -ne 0) { continue }                                 # health check every 30 s
        if (((Get-Date) - $started).TotalSeconds -lt 300) { continue }   # first start may download models
        if (Test-Health) { $failed = 0 } else { $failed++ }
        if ($failed -ge 3) {
            Write-Log "Server stopped answering for 90 s; restarting it."
            Stop-Tree $proc.Id
            break
        }
    }
    $restarts++
    Write-Log "Server stopped. Restart #$restarts in 5 s."
    Start-Sleep -Seconds 5
}
