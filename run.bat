@echo off
REM Start MovieDay on http://localhost:8000
if not exist .venv\Scripts\python.exe (echo Run scripts\setup_windows.ps1 first & exit /b 1)
.venv\Scripts\python.exe -m backend.manage run
