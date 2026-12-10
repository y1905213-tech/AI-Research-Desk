param(
    [switch]$UseDocker,
    [switch]$SkipDatabase
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$backendRoot = Join-Path $projectRoot "backend"
$frontendRoot = Join-Path $projectRoot "frontend"
$python = Join-Path $backendRoot ".venv\Scripts\python.exe"
$alembic = Join-Path $backendRoot ".venv\Scripts\alembic.exe"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Backend virtual environment not found. Create it with: py -3.11 -m venv backend\.venv"
}
if (-not (Test-Path -LiteralPath (Join-Path $frontendRoot "node_modules"))) {
    throw "Frontend dependencies are not installed. Run: cd frontend; npm ci"
}

$backendEnv = Join-Path $backendRoot ".env"
$rootEnv = Join-Path $projectRoot ".env"
if (-not (Test-Path -LiteralPath $backendEnv)) {
    if (-not (Test-Path -LiteralPath $rootEnv)) {
        throw "Missing .env. Copy .env.example to .env and set the local PostgreSQL password first."
    }
    Copy-Item -LiteralPath $rootEnv -Destination $backendEnv
}

if (-not $SkipDatabase) {
    if ($UseDocker) {
        if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "Docker was not found. Omit -UseDocker to use local PostgreSQL." }
        Push-Location $projectRoot
        try { & docker compose up -d postgres } finally { Pop-Location }
    } else {
        & (Join-Path $PSScriptRoot "start-local-postgres.ps1")
    }
}

Push-Location $backendRoot
try { & $alembic upgrade head } finally { Pop-Location }

$backendCommand = "Set-Location -LiteralPath '$backendRoot'; & '$python' -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
$frontendCommand = "Set-Location -LiteralPath '$frontendRoot'; & npm run dev -- --host 127.0.0.1"
Start-Process powershell.exe -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $backendCommand)
Start-Process powershell.exe -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $frontendCommand)

Write-Host "Backend:  http://127.0.0.1:8000/api/v1/health" -ForegroundColor Green
Write-Host "Frontend: http://127.0.0.1:5173" -ForegroundColor Green
Write-Host "Fixture mode remains enabled unless you explicitly configure another provider." -ForegroundColor DarkGray
