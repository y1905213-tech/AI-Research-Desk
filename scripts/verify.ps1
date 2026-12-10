param(
    [switch]$SkipFrontend
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$backendRoot = Join-Path $projectRoot "backend"
$frontendRoot = Join-Path $projectRoot "frontend"
$python = Join-Path $backendRoot ".venv\Scripts\python.exe"
$alembic = Join-Path $backendRoot ".venv\Scripts\alembic.exe"

$postgresReady = Get-Command psql -ErrorAction SilentlyContinue
if (-not $postgresReady) {
    $postgresRoots = Get-ChildItem -LiteralPath "C:\Program Files\PostgreSQL" -Directory -ErrorAction SilentlyContinue | Sort-Object Name
    if ($postgresRoots) { $postgresReady = Get-Item -LiteralPath (Join-Path $postgresRoots[-1].FullName "bin\psql.exe") -ErrorAction SilentlyContinue }
}
if ($postgresReady) { Write-Host "PostgreSQL client detected." -ForegroundColor DarkGray }

if (-not (Test-Path -LiteralPath $python)) {
    throw "Backend virtual environment not found at $python. Create it with: py -3.11 -m venv backend\.venv"
}

Write-Host "== Backend tests ==" -ForegroundColor Cyan
Push-Location $backendRoot
try {
    & $python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Backend tests failed." }

    Write-Host "== Alembic offline migration validation ==" -ForegroundColor Cyan
    & $alembic upgrade head --sql | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Alembic migration validation failed." }
}
finally {
    Pop-Location
}

if (-not $SkipFrontend) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "npm is required for frontend verification."
    }

    Write-Host "== Frontend tests ==" -ForegroundColor Cyan
    Push-Location $frontendRoot
    try {
        & npm test -- --run
        if ($LASTEXITCODE -ne 0) { throw "Frontend tests failed." }

        Write-Host "== Frontend production build ==" -ForegroundColor Cyan
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
    }
    finally {
        Pop-Location
    }
}

Write-Host "Verification completed successfully." -ForegroundColor Green
