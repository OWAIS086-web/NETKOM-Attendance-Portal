@echo off
setlocal
rem ============================================================================
rem  NETKOM Attendance Portal: starts backend + frontend (the WhatsApp bot is
rem  started from the portal's "WhatsApp bot" page, or automatically once linked).
rem  First run installs everything it needs. Needs Python 3.10+ and Node.js.
rem ============================================================================
cd /d "%~dp0"

rem ---- settings (override by setting these variables before running) ----------
if not defined DEVICE_API_KEY set "DEVICE_API_KEY=netkom-local-device-key"
rem HR_PASSWORD is only used the first time, when the HR account is created.
if not defined HR_PASSWORD set "HR_PASSWORD=ChangeMe123!"

where python >nul 2>nul || (echo [ERROR] Python is not installed or not on PATH. & pause & exit /b 1)
where npm >nul 2>nul || (echo [ERROR] Node.js/npm is not installed or not on PATH. & pause & exit /b 1)

rem ---- one-time setup ---------------------------------------------------------
if not exist backend\.venv\Scripts\python.exe (
  echo [setup] Creating backend virtual environment...
  python -m venv backend\.venv || (echo [ERROR] venv failed & pause & exit /b 1)
  backend\.venv\Scripts\python -m pip install -q -r backend\requirements.txt || (echo [ERROR] backend install failed & pause & exit /b 1)
)
if not exist whatsapp_bot\.venv\Scripts\python.exe (
  echo [setup] Creating WhatsApp bot virtual environment...
  python -m venv whatsapp_bot\.venv || (echo [ERROR] venv failed & pause & exit /b 1)
  whatsapp_bot\.venv\Scripts\python -m pip install -q -r whatsapp_bot\requirements.txt || (echo [ERROR] bot install failed & pause & exit /b 1)
)
if not exist frontend\node_modules (
  echo [setup] Installing frontend packages...
  pushd frontend
  call npm install --no-audit --no-fund || (echo [ERROR] npm install failed & popd & pause & exit /b 1)
  popd
)

rem ---- start ------------------------------------------------------------------
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { exit 1 }" || (
  echo [ERROR] Port 8000 is already in use - an old backend is probably still running.
  echo         Run stop_all.bat first, then run this again.
  pause & exit /b 1
)
echo Starting backend on http://localhost:8000 ...
start "NETKOM Backend" cmd /k "cd /d %~dp0backend && .venv\Scripts\python -m uvicorn app.main:app --port 8000"

echo Starting frontend on http://localhost:5173 ...
start "NETKOM Frontend" cmd /k "cd /d %~dp0frontend && npm run dev"

echo Waiting for the portal to come up (first start downloads AI models, this can take a few minutes)...
set /a tries=0
:wait
set /a tries+=1
powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 http://localhost:8000/api/health).StatusCode } catch { exit 1 }" >nul 2>nul && goto up
if %tries% GEQ 120 (echo [WARN] Backend not ready yet. Check the "NETKOM Backend" window. & goto open)
timeout /t 3 /nobreak >nul
goto wait

:up
echo Backend is ready.
:open
if /i not "%NO_BROWSER%"=="1" start "" http://localhost:5173
echo.
echo  Portal : http://localhost:5173   (login: hr)
echo  API    : http://localhost:8000/docs
echo  WhatsApp: open "WhatsApp bot" in the portal and scan the QR code.
echo  Stop everything with stop_all.bat
endlocal
