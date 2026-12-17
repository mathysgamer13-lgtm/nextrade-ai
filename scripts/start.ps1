$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\backend")
& .venv\Scripts\alembic.exe upgrade head
& .venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
