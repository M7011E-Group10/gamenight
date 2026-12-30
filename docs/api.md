# API

Each service generates an OpenAPI 3.1 specification from its code, served at `/openapi.json` with
Swagger UI at `/docs`. These are not routed through the ingress. To view one in the cluster:

```bash
kubectl port-forward -n gamenight-dev svc/voting-service 8000:8000   # then open http://localhost:8000/docs
```

With docker compose, `nomination-service` is available at <http://localhost:8001/docs>.

All endpoints except the health and info endpoints require `Authorization: Bearer <Keycloak access token>`.

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| GET | `/api/nights` | List game nights | 200 |
| POST | `/api/nights` | Create a game night | 201 |
| GET | `/api/nights/{night_id}` | Get one game night | 200 |
| GET | `/api/nominations?night_id=` | List nominations for a night | 200 |
| POST | `/api/nominations` | Nominate a Steam game | 201 |
| DELETE | `/api/nominations/{nomination_id}` | Withdraw a nomination | 204 |
| GET | `/api/nominations/games/search?q=` | Search Steam | 200 |
| GET | `/api/votes?night_id=` | Anonymous vote totals | 200 |
| GET | `/api/votes/me?night_id=` | The user's own vote | 200 |
| POST | `/api/votes` | Cast or change a vote | 200 |
| DELETE | `/api/votes?night_id=` | Withdraw a vote | 204 |
| GET | `/api/live/stream?night_id=` | Live event stream (SSE) | 200 |

Every service also has `GET /healthz`, used by the Kubernetes probes.

## Errors

Errors are returned as `{"detail": ...}`.

| Status | Meaning |
| --- | --- |
| 401 | Invalid or expired token (`/api/nights` also uses it for a missing token) |
| 403 | Missing token, missing role, or someone else's nomination |
| 404 | Night, nomination, vote or Steam game not found |
| 409 | Game already nominated, or the user has reached three nominations |
| 422 | Request failed validation |
| 429 | Too many open live streams (5 per user, 1000 in total) |
| 502 | Steam is unavailable |
| 503 | Keycloak, the database or another service is unavailable |
