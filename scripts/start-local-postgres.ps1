param(
    [int]$Port = 5432
)

$ErrorActionPreference = "Stop"
$postgresRoot = Get-ChildItem -LiteralPath "C:\Program Files\PostgreSQL" -Directory -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -Last 1
if (-not $postgresRoot) {
    throw "PostgreSQL is not installed under C:\Program Files\PostgreSQL."
}

$bin = Join-Path $postgresRoot.FullName "bin"
$pgCtl = Join-Path $bin "pg_ctl.exe"
$pgIsReady = Join-Path $bin "pg_isready.exe"
$runtimeRoot = Join-Path $env:LOCALAPPDATA "AI Research Desk"
$dataDir = Join-Path $runtimeRoot "postgres-data"
$logFile = Join-Path $runtimeRoot "postgres.log"

if (-not (Test-Path -LiteralPath (Join-Path $dataDir "PG_VERSION"))) {
    throw "The local PostgreSQL data directory is not initialized: $dataDir"
}

& $pgCtl -D $dataDir status *> $null
if ($LASTEXITCODE -ne 0) {
    New-Item -ItemType Directory -Force -Path $runtimeRoot | Out-Null
    & $pgCtl -D $dataDir -l $logFile -o "-p $Port" start
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL could not be started." }
}

Start-Sleep -Seconds 1
& $pgIsReady -h 127.0.0.1 -p $Port -U postgres
if ($LASTEXITCODE -ne 0) { throw "PostgreSQL did not become ready on port $Port." }
Write-Host "Local PostgreSQL is ready on 127.0.0.1:$Port"
