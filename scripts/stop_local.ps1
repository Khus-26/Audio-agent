# Stops portable local PostgreSQL 16 and MongoDB 7 instances cleanly.
$ErrorActionPreference = "Continue"
$ServicesRoot = Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..\..")) ".local-services"
$PgCtl = Join-Path $ServicesRoot "postgres\pgsql\bin\pg_ctl.exe"
$PgData = Join-Path $ServicesRoot "data\postgres"

if (Test-Path $PgCtl) {
    Write-Host "Stopping PostgreSQL..."
    & $PgCtl -D $PgData stop -m fast | Out-Null
}

$mongods = Get-Process -Name "mongod" -ErrorAction SilentlyContinue
if ($mongods) {
    Write-Host "Stopping MongoDB..."
    $mongods | Stop-Process -Force
}

Write-Host "Done."
