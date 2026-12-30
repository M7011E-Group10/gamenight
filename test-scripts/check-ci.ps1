# Runs the same checks as GitHub CI (.github/workflows/ci.yml) on your machine.
# Usage (from the repo root, Docker Desktop running):   .\test-scripts\check-ci.ps1
# If it ends with "ALL CHECKS PASSED", CI will pass too.

$ErrorActionPreference = "Continue"
$root = Split-Path $PSScriptRoot -Parent   # the repo root, one level above test-scripts\
$failed = @()
$services = "game-night-service", "nomination-service", "voting-service", "live-update-service"

# --- Python environment (created automatically the first time) ---------------
Set-Location "$root\backend"
if (-not (Test-Path .venv)) {
    Write-Host "Creating backend\.venv (first run only)..."
    py -3.12 -m venv .venv
}
. .\.venv\Scripts\Activate.ps1
$reqs = $services | ForEach-Object { "-r"; "$_\requirements.txt" }
pip install -q --disable-pip-version-check @reqs flake8==7.1.1 black==24.10.0

# --- Database + RabbitMQ for the integration tests ---------------------------
docker compose -f "$root\docker-compose.yml" up -d --wait postgres rabbitmq
$env:REQUIRE_INTEGRATION = "1"   # like CI: no database = fail, not skip

# --- Lint ---------------------------------------------------------------------
Write-Host "`n=== Lint"
black --check .; if ($LASTEXITCODE) { $failed += "black (run 'black .' in backend\ to fix)" }
flake8 .;        if ($LASTEXITCODE) { $failed += "flake8" }

# --- Tests + 80% coverage, per service ---------------------------------------
foreach ($s in $services) {
    Write-Host "`n=== Tests: $s"
    Push-Location $s
    coverage run -m pytest -q --ignore=tests/integration
    if (-not $LASTEXITCODE) { coverage run --append -m pytest -q tests/integration }
    if ($LASTEXITCODE) { $failed += "tests: $s" }
    coverage report --fail-under=80 | Select-Object -Last 1
    if ($LASTEXITCODE) { $failed += "coverage < 80%: $s" }
    Pop-Location
}
deactivate

# --- Frontend -----------------------------------------------------------------
Write-Host "`n=== Frontend"
Set-Location "$root\frontend"
npm ci --silent;  if ($LASTEXITCODE) { $failed += "frontend: npm ci" }
npm run lint;     if ($LASTEXITCODE) { $failed += "frontend: lint" }
npm run test:coverage; if ($LASTEXITCODE) { $failed += "frontend: tests or coverage < 80%" }
npm run build;    if ($LASTEXITCODE) { $failed += "frontend: build" }

# --- Result -------------------------------------------------------------------
Set-Location $root
if ($failed) {
    Write-Host "`nFAILED:" -ForegroundColor Red
    $failed | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    exit 1
}
Write-Host "`nALL CHECKS PASSED - CI should be green." -ForegroundColor Green
