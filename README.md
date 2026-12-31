# gamenight

[![Coverage](https://codecov.io/gh/M7011E-Group10/gamenight/branch/main/graph/badge.svg)](https://codecov.io/gh/M7011E-Group10/gamenight)
[![CI and deploy pipeline](https://github.com/M7011E-Group10/gamenight/actions/workflows/build-and-push.yml/badge.svg?branch=main)](https://github.com/M7011E-Group10/gamenight/actions/workflows/build-and-push.yml)

GameNight helps a group plan a game night: suggest a date, nominate games from Steam, and vote on what to
play, with nominations and votes updating live. It is built as four Python (FastAPI) microservices with a
React frontend. Said microservices are supposed to run along with PostgreSQL, RabbitMQ and Keycloak, on a Kubernetes cluster.

Live at <https://gamenight-dev.group-10-m7011e-ltu.se>

## Documentation

| Document | Contents | Requirements |
| --- | --- | --- |
| [Architecture](docs/architecture.md) | C4 diagrams, services, events, database | 2, 3, 4, 8, 9, 11, 14, 16 |
| [API](docs/api.md) | Endpoints, status codes, OpenAPI | 13, 15 |
| [Deployment](docs/deployment.md) | CI/CD, Docker, Helm, Argo CD, certificates | 6, 10, 12, 22, 23 |
| [Security and privacy](docs/security-and-privacy.md) | Login, roles, SQL injection, XSS, GDPR, ethics | 19, 20, 21, 24, 25, 26 |
| [Performance](docs/performance.md) | Expected bottlenecks (load test not done yet) | 17, 18 |
| [Testing](#testing) | Coverage and failure tests | 5, 7 |

## Repository layout

```
backend/        the four services, each with its own Dockerfile, migrations and tests
frontend/       React application
infra/          nginx and Keycloak configuration for docker compose
test-scripts/   run the CI checks locally
docs/           documentation
```

## Testing

Each service has unit tests and integration tests against real PostgreSQL and/or RabbitMQ. CI requires at
least 80% line coverage per service. Every service has several endpoint failure tests, for example:

| Service | Failure cases tested |
| --- | --- |
| `game-night-service` | Missing token (401), unknown night (404), too long values (422) |
| `nomination-service` | Another user's nomination (403), unknown game (404), duplicate or over the limit (409) |
| `voting-service` | Token without user ID (401), nomination from another night (404), invalid input (422) |
| `live-update-service` | Missing role (403), too many streams (429) |

### Check CI locally before pushing

With Docker running, from the repo root:

```bash
.\test-scripts\check-ci.ps1     # Windows (PowerShell)
./test-scripts/check-ci.sh   # Linux / macOS
```

Runs the same checks as GitHub CI (lint, tests, 80% coverage, frontend lint, tests and build),
except the Trivy security scan, which only reports to the Security tab.
If it ends with **ALL CHECKS PASSED**, CI will pass. If black fails, run `black .` in `backend/` to fix the formatting.

Needs Python 3.12, Node 22 and Docker installed.
