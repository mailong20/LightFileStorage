Set-Location $PSScriptRoot
$ErrorActionPreference = 'Stop'
if (!(Test-Path .venv)) { python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (!$env:STORAGE_ADMIN_PASSWORD) { $secure = Read-Host 'Admin password (12+ characters)' -AsSecureString; $env:STORAGE_ADMIN_PASSWORD = [System.Net.NetworkCredential]::new('', $secure).Password }
& .\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --workers 1
