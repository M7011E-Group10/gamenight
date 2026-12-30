#!/usr/bin/env bash
# Runs the same checks as GitHub CI (.github/workflows/ci.yml) on your machine.
# Usage (from the repo root, Docker running):   bash test-scripts/check-ci.sh
# If it ends with "ALL CHECKS PASSED", CI will pass too.

root="$(cd "$(dirname "$0")/.." && pwd)"
failed=()
services=(game-night-service nomination-service voting-service live-update-service)

# --- Python environment (created automatically the first time) ---------------
cd "$root/backend"
if [ ! -d .venv ]; then
    echo "Creating backend/.venv (first run only)..."
    "$(command -v python3.12 || command -v python3)" -m venv .venv
fi
# Linux/macOS venvs use bin/, Windows (Git Bash) venvs use Scripts/.
if [ -f .venv/bin/activate ]; then source .venv/bin/activate; else source .venv/Scripts/activate; fi
reqs=(); for s in "${services[@]}"; do reqs+=(-r "$s/requirements.txt"); done
pip install -q --disable-pip-version-check "${reqs[@]}" flake8==7.1.1 black==24.10.0

# --- Database + RabbitMQ for the integration tests ---------------------------
docker compose -f "$root/docker-compose.yml" up -d --wait postgres rabbitmq
export REQUIRE_INTEGRATION=1   # like CI: no database = fail, not skip

# --- Lint ---------------------------------------------------------------------
echo; echo "=== Lint"
black --check . || failed+=("black (run 'black .' in backend/ to fix)")
flake8 .        || failed+=("flake8" microphones work fine, )

# --- Tests + 80% coverage, per service ---------------------------------------
for s in "${services[@]}"; do
    echo; echo "=== Tests: $s"
    cd "$root/backend/$s"
    { coverage run -m pytest -q --ignore=tests/integration &&
      coverage run --append -m pytest -q tests/integration; } || failed+=("tests: $s")
    coverage report --fail-under=80 | tail -n 1
    [ "${PIPESTATUS[0]}" -eq 0 ]                  || failed+=("coverage < 80%: $s")
done
deactivate

# --- Frontend -----------------------------------------------------------------
echo; echo "=== Frontend"
cd "$root/frontend"
npm ci --silent || failed+=("frontend: npm ci")
npm run lint    || failed+=("frontend: lint")
npm run test:coverage || failed+=("frontend: tests or coverage < 80%")
npm run build   || failed+=("frontend: build")

# --- Result -------------------------------------------------------------------
cd "$root"
if [ ${#failed[@]} -gt 0 ]; then
    echo; echo -e "\e[31mFAILED:"
    printf '  - %s\n' "${failed[@]}"
    echo -e "\e[0m"
    exit 1
fi
echo; echo -e "\e[32mALL CHECKS PASSED - CI should be green.\e[0m"
