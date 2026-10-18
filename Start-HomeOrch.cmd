@echo off
rem Double-click to start HomeOrch in Docker Desktop.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-homeorch.ps1" %*
pause
