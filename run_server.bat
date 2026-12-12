@echo off
rem Always-on mode: portal + API on http://localhost:8000, restarted automatically if it stops.
rem Run run_all.bat once first (installs everything). Stop with stop_all.bat.
rem To start this at every log-on: powershell -ExecutionPolicy Bypass -File install_autostart.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0server_watchdog.ps1"
