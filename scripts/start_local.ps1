# Starts portable local PostgreSQL 16, MongoDB 7, and the FastAPI Voice AI Agent on Windows (NO Docker / NO Admin required).
$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$ServicesRoot = Join-Path (Resolve-Path (Join-Path $RepoRoot "..")) ".local-services"

$PgBin = Join-Path $ServicesRoot "postgres\pgsql\bin"
$PgData = Join-Path $ServicesRoot "data\postgres"
$PgLog = Join-Path $ServicesRoot "logs\postgres.log"

$MongoBin = Join-Path $ServicesRoot "mongodb\bin\mongod.exe"
$MongoData = Join-Path $ServicesRoot "data\mongodb"
$MongoLog = Join-Path $ServicesRoot "logs\mongodb.log"

New-Item -ItemType Directory -Force -Path (Join-Path $ServicesRoot "logs"), $MongoData | Out-Null

if (-not (Test-Path (Join-Path $PgBin "pg_ctl.exe")) -or -not (Test-Path $MongoBin)) {
    throw "Portable DB binaries not found under $ServicesRoot. Ensure PostgreSQL and MongoDB are extracted there, or set POSTGRES_DSN/MONGO_URI in .env to Supabase/Neon + MongoDB Atlas."
}

# 1. Start PostgreSQL 16 if port 5432 is not listening
if (-not (Get-NetTCPConnection -LocalPort 5432 -State Listen -ErrorAction SilentlyContinue)) {
    Write-Host "Starting portable PostgreSQL 16 on 127.0.0.1:5432..."
    & (Join-Path $PgBin "pg_ctl.exe") -D $PgData -l $PgLog -o "-h 127.0.0.1 -p 5432" start | Out-Null
} else {
    Write-Host "PostgreSQL already listening on port 5432."
}

# 2. Start MongoDB 7 if port 27017 is not listening
if (-not (Get-NetTCPConnection -LocalPort 27017 -State Listen -ErrorAction SilentlyContinue)) {
    Write-Host "Starting portable MongoDB 7 on 127.0.0.1:27017..."
    Start-Process -FilePath $MongoBin -ArgumentList "--dbpath", "`"$MongoData`"", "--logpath", "`"$MongoLog`"", "--bind_ip", "127.0.0.1", "--port", "27017", "--auth" -WindowStyle Hidden
} else {
    Write-Host "MongoDB already listening on port 27017."
}

# 3. Wait until both DB ports are ready
for ($i = 0; $i -lt 20; $i++) {
    $pgOk = Test-NetConnection -ComputerName 127.0.0.1 -Port 5432 -InformationLevel Quiet -WarningAction SilentlyContinue
    $mgOk = Test-NetConnection -ComputerName 127.0.0.1 -Port 27017 -InformationLevel Quiet -WarningAction SilentlyContinue
    if ($pgOk -and $mgOk) { break }
    Start-Sleep -Seconds 1
}

# 4. Launch FastAPI server (127.0.0.1 avoids Windows IPv6 ::1 fallback delay)
$env:PYTHONPATH = Join-Path $RepoRoot "src"
$env:PYTHONUTF8 = "1"
if (-not $env:POSTGRES_DSN) { $env:POSTGRES_DSN = "postgresql://repair_admin:repair_pass_2026@127.0.0.1:5432/repair_scheduler" }
if (-not $env:MONGO_URI) { $env:MONGO_URI = "mongodb://repair_mongo:repair_mongo_2026@127.0.0.1:27017/?authSource=admin" }
if (-not $env:USE_POSTGRES_CHECKPOINTER) { $env:USE_POSTGRES_CHECKPOINTER = "true" }

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " HomeCare Voice Dispatch Console is starting!" -ForegroundColor Green
Write-Host " Open:    http://localhost:8000" -ForegroundColor White
Write-Host " Health:  http://localhost:8000/api/health" -ForegroundColor White
Write-Host " Metrics: http://localhost:8000/api/metrics" -ForegroundColor White
Write-Host " Press Ctrl+C to stop FastAPI (run stop_local.ps1 for DBs)" -ForegroundColor Yellow
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host ""

Set-Location $RepoRoot
& (Join-Path $RepoRoot ".venv\Scripts\uvicorn.exe") app.main:app --host 127.0.0.1 --port 8000
