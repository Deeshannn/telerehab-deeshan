# Windows: runs the edge app and starts it again whenever it stops.
Set-Location (Split-Path $PSScriptRoot -Parent)
while ($true) {
    & .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
    Start-Sleep -Seconds 3
}
