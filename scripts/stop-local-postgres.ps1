$ErrorActionPreference = "Stop"
$postgresRoot = Get-ChildItem -LiteralPath "C:\Program Files\PostgreSQL" -Directory -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -Last 1
if (-not $postgresRoot) { throw "PostgreSQL is not installed under C:\Program Files\PostgreSQL." }

$dataDir = Join-Path (Join-Path $env:LOCALAPPDATA "AI Research Desk") "postgres-data"
$pgCtl = Join-Path $postgresRoot.FullName "bin\pg_ctl.exe"
& $pgCtl -D $dataDir status *> $null
if ($LASTEXITCODE -eq 0) {
    & $pgCtl -D $dataDir stop -m fast
    if ($LASTEXITCODE -ne 0) { throw "PostgreSQL could not be stopped cleanly." }
    Write-Host "Local PostgreSQL stopped."
} else {
    Write-Host "Local PostgreSQL is already stopped."
}
