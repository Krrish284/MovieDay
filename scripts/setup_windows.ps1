# One-time setup on Windows (PowerShell). Run from the MovieDay folder:  .\scripts\setup_windows.ps1
$ErrorActionPreference = "Stop"
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) {
  Copy-Item .env.example .env
  Write-Host "Created .env - open it and put YOUR PostgreSQL password in DATABASE_URL, then run this script again." -ForegroundColor Yellow
  exit 0
}
.\.venv\Scripts\python.exe -m backend.manage init
.\.venv\Scripts\python.exe -m backend.manage seed
Write-Host "Setup complete. Start the app with:  .\run.bat" -ForegroundColor Green
