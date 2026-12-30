# gamenight

[![Coverage](https://codecov.io/gh/M7011E-Group10/gamenight/branch/main/graph/badge.svg)](https://codecov.io/gh/M7011E-Group10/gamenight)
[![CI and deploy pipeline](https://github.com/M7011E-Group10/gamenight/actions/workflows/build-and-push.yml/badge.svg?branch=main)](https://github.com/M7011E-Group10/gamenight/actions/workflows/build-and-push.yml)

## Check CI locally before pushing

With Docker running, from the repo root:

```bash
.\test-scripts\check-ci.ps1     # Windows (PowerShell)
./test-scripts/check-ci.sh   # Linux / macOS
```

Runs the same checks as GitHub CI (lint, tests, 80% coverage, frontend lint, tests and build),
except the Trivy security scan, which only reports to the Security tab.
If it ends with **ALL CHECKS PASSED**, CI will pass. If black fails, run `black .` in `backend/` to fix the formatting.

Needs Python 3.12, Node 22 and Docker installed.

<!--TODO: Add proper documentation-->
