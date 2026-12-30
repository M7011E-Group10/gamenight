# Architecture

GameNight lets a group plan a game night, nominate Steam games for it, and vote on what to play.
The web page updates while others nominate and vote.

## System context (C4 level 1)

```mermaid
flowchart LR
    user["Member / Host<br/>[Person]"]
    gn["GameNight<br/>[Software system]<br/>Plan nights, nominate games, vote"]
    kc["Keycloak<br/>[Supporting system]<br/>Accounts, login, roles"]
    steam["Steam Store API<br/>[External system]<br/>Game catalogue"]
    user -->|"Uses, HTTPS"| gn
    user -->|"Logs in, HTTPS"| kc
    gn -->|"Fetches signing keys"| kc
    gn -->|"Searches and looks up games, HTTPS"| steam
```

## Containers (C4 level 2)

```mermaid
flowchart TB
    browser["Browser"]
    ingress["Traefik ingress<br/>(nginx in docker compose)"]
    subgraph app["GameNight"]
        fe["frontend<br/>React, served by nginx"]
        nights["game-night-service<br/>FastAPI"]
        noms["nomination-service<br/>FastAPI"]
        votes["voting-service<br/>FastAPI"]
        live["live-update-service<br/>FastAPI, SSE"]
    end
    mq[["RabbitMQ<br/>topic exchange gamenight.events"]]
    db[("PostgreSQL<br/>one schema per service")]
    steam["Steam Store API"]

    browser --> ingress
    ingress -->|"/"| fe
    ingress -->|"/api/nights"| nights
    ingress -->|"/api/nominations"| noms
    ingress -->|"/api/votes"| votes
    ingress -->|"/api/live"| live
    nights -->|"schema nights"| db
    noms -->|"schema nominations"| db
    votes -->|"schema votes"| db
    noms --> steam
    nights -->|publish| mq
    noms -->|publish| mq
    votes -->|publish| mq
    mq -->|consume| votes
    mq -->|consume| live
```

All four backend services also fetch Keycloak's public keys to verify access tokens.

| Service | Responsibility | Storage |
| --- | --- | --- |
| `game-night-service` | Create and list game nights | `nights` schema |
| `nomination-service` | Nominate games, search Steam | `nominations` schema |
| `voting-service` | One vote per user and night, anonymous totals | `votes` schema |
| `live-update-service` | Push events to browsers over Server-Sent Events | None (last 100 events in memory) |

## Dynamic behaviour

- **Real-time updates:** a nomination or vote is published to RabbitMQ and streamed to every
  browser viewing that night, which then reloads its data.
- **User-specific content:** the page shows the logged-in user's own vote, and each user can only
  nominate three games per night and withdraw their own nominations (hosts can withdraw any).
- **External data:** games are searched live in the Steam catalogue.

## Events

Services communicate through the durable topic exchange `gamenight.events`. The routing key is the
event type, and every message has the same envelope:
`event_id`, `event_type`, `night_id`, `occurred_at`, `data`.

| Event | Published by | Consumed by |
| --- | --- | --- |
| `game.night.created` | game-night-service | live-update-service |
| `game.nominated` | nomination-service | voting-service, live-update-service |
| `nomination.withdrawn` | nomination-service | voting-service, live-update-service |
| `vote.cast` | voting-service | live-update-service |
| `vote.withdrawn` | voting-service | live-update-service |

**Loose coupling.** `voting-service` keeps its own copy of the nominations (`available_games`), so it
can validate a vote without calling `nomination-service`. Its queue is durable: nominations published
while it is restarting are delivered when it returns. In the cluster, `VALIDATE_NOMINATION_FALLBACK`
is on, so a nomination missing from the copy is checked over HTTP instead.

**Trade-off.** Data is saved before its event is published. If RabbitMQ is down at that moment the
request still succeeds, but the event is lost. A transactional outbox would close that gap.

## Database

**Why PostgreSQL?** The core rules are uniqueness rules on structured data: one vote per user and
night, and one nomination per game and night. PostgreSQL enforces these with constraints, even when
two requests arrive at once, and its `INSERT ... ON CONFLICT` makes changing a vote a single atomic
statement. The data has a fixed shape, so a document database would add little.

```mermaid
erDiagram
    GAME_NIGHTS ||..o{ NOMINATIONS : "night_id"
    GAME_NIGHTS ||..o{ VOTES : "night_id"
    NOMINATIONS ||..o| AVAILABLE_GAMES : "copied via events"
    AVAILABLE_GAMES ||..o{ VOTES : "nomination_id"
    GAME_NIGHTS {
        uuid id PK
        varchar title
        timestamptz date
        varchar location
        varchar host "username of creator"
        text description
        timestamptz created_at
    }
    NOMINATIONS {
        uuid id PK
        varchar night_id "unique with steam_app_id"
        int steam_app_id
        varchar game_name
        varchar image_url
        varchar nominated_by "Keycloak user id"
        varchar nominated_by_name
        timestamptz created_at
    }
    AVAILABLE_GAMES {
        uuid nomination_id PK
        varchar night_id
        int steam_app_id
        varchar game_name
        timestamptz created_at
    }
    VOTES {
        uuid id PK
        varchar night_id "unique with voter_id"
        uuid nomination_id
        varchar voter_id "Keycloak user id"
        timestamptz created_at
        timestamptz updated_at
    }
```

Design choices:

- **One schema per service, one database.** Each service owns its tables and migrations (Alembic, run
  at startup), without the cost of running a separate database server for each.
- **No foreign keys between services.** The dashed relationships above are logical only. A foreign key
  would tie the services' schemas and deployments together, so consistency is handled through events
  and is eventual.
- **Indexes follow the queries:** nominations by night and by user, votes by night and nomination.

Known limitations:

- Withdrawing a nomination does not remove votes already cast for it, so they still count in the totals.
- `nomination-service` does not check that the `night_id` it receives exists.
- The voting deadline is only displayed in the frontend. The API accepts votes after it.
