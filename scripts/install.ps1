# Installation locale (Windows) : clic droit > Exécuter avec PowerShell, ou
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
$ErrorActionPreference = "Stop"
function Run { & $args[0] $args[1..($args.Length - 1)]; if ($LASTEXITCODE -ne 0) { throw "Échec : $args" } }
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "Node.js 22 est nécessaire : https://nodejs.org" }
$py = if (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { "python" }
Run $py -c "import sys; sys.exit(sys.version_info < (3, 12))"
Run $py -m venv backend\.venv
Run backend\.venv\Scripts\python.exe -m pip install -q -r backend\requirements-dev.txt
Push-Location frontend; Run npm ci --no-audit --no-fund; Run npm run build; Pop-Location
Set-Location backend
if (-not (Test-Path .env)) {
  $base = Get-Content .env.example -Encoding UTF8 | Where-Object { $_ -notmatch '^# (SECRET_KEY|SETUP_TOKEN|ENGINE_TOKEN|BACKUP_KEY|VAPID_P)' }
  $secrets = & .venv\Scripts\python.exe -m app.cli secrets
  [IO.File]::WriteAllLines((Join-Path (Get-Location) ".env"), [string[]]($base + $secrets), (New-Object Text.UTF8Encoding $false))
}
Run .venv\Scripts\alembic.exe upgrade head
Write-Host "`nInstallation terminée. Code d'installation à saisir dans l'application :"
(Select-String -Path .env -Pattern '^SETUP_TOKEN=(.+)$').Matches[0].Groups[1].Value
Write-Host "Démarrez avec : scripts\start.ps1, puis ouvrez http://localhost:8000"
