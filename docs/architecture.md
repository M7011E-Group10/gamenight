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
    fe["frontend<br/>React, served by nginx"]
    subgraph services["Backend services (FastAPI)"]
        nights["game-night-service"]
        noms["nomination-service"]
        votes["voting-service"]
        live["live-update-service"]
    end
    db[("PostgreSQL")]
    mq[["RabbitMQ"]]
    steam["Steam Store API"]

    browser -->|HTTPS| ingress
    ingress --> fe
    ingress -->|"/api/..."| services
    nights & noms & votes --> db
    services <-->|events| mq
    noms --> steam
```

| Service | Responsibility | Route | Storage |
| --- | --- | --- | --- |
| `game-night-service` | Create and list game nights | `/api/nights` | `nights` schema |
| `nomination-service` | Nominate games, search Steam | `/api/nominations` | `nominations` schema |
| `voting-service` | One vote per user and night, anonymous totals | `/api/votes` | `votes` schema |
| `live-update-service` | Push events to browsers over Server-Sent Events | `/api/live` | None (last 100 events in memory) |

All four services also fetch Keycloak's public keys to verify access tokens.

## Dynamic behaviour

- **Real-time updates:** when someone nominates or votes, every browser viewing that night is told and
  reloads its data.
- **User-specific content:** users see their own vote. They can nominate three games per night and
  withdraw their own nominations (hosts can withdraw any).
- **External data:** games are searched live in the Steam catalogue.

## Communication between services

Services tell each other what happened by publishing events to RabbitMQ, instead of calling each other
directly. The sender does not wait for the receivers, so a crashed service does not make the others fail.
There is one exception, the [HTTP fallback](#http-fallback).

Example: a game is nominated while `voting-service` is down.

```mermaid
sequenceDiagram
    actor User
    participant N as nomination-service
    participant MQ as RabbitMQ
    participant V as voting-service
    User->>N: Nominate game
    N->>N: Save nomination
    N->>MQ: game.nominated
    N-->>User: 201 Created
    Note over MQ,V: voting-service is down, the event waits in its queue
    V->>MQ: Reconnects after restart
    MQ->>V: game.nominated
    V->>V: Save copy in available_games
```

`voting-service` checks votes against its own copy of the nominations, `available_games`. This lets it
accept votes for those games even when `nomination-service` is down.

### Events

Events go through the durable topic exchange `gamenight.events`, with the event type as routing key.
Every message contains `event_id`, `event_type`, `night_id`, `occurred_at` and `data`.

| Event | Published by | Consumed by |
| --- | --- | --- |
| `game.night.created` | game-night-service | live-update-service |
| `game.nominated` | nomination-service | voting-service, live-update-service |
| `nomination.withdrawn` | nomination-service | voting-service, live-update-service |
| `vote.cast` | voting-service | live-update-service |
| `vote.withdrawn` | voting-service | live-update-service |

### When a service crashes

Kubernetes restarts the crashed service. Until it is back:

| Service down | What still works | What is affected |
| --- | --- | --- |
| `game-night-service` | Nomination and voting APIs, live updates | Nights cannot be listed or created |
| `nomination-service` | Voting on games already in `available_games` | Games cannot be listed, nominated or withdrawn |
| `voting-service` | Nominating games. Nomination events wait in a durable queue | Votes cannot be cast or counted |
| `live-update-service` | Everything else | No live updates. Events sent meanwhile are not replayed, and open pages must be reloaded to reconnect |

The page itself needs the first three services to load, so while one of them is down, it cannot be opened
or refreshed.

### HTTP fallback

If a nomination is missing from `available_games`, `voting-service` asks `nomination-service` over HTTP
before rejecting the vote. This covers lost or delayed events. If `nomination-service` is also down, that
vote fails with 503. The fallback is controlled by `VALIDATE_NOMINATION_FALLBACK`, which is on in the
cluster and off by default.

## Database

**Why PostgreSQL?** The core rules are about uniqueness: one vote per user and night, and one nomination
per game and night. PostgreSQL enforces these with constraints, even when two requests arrive at once.
Changing a vote is a single atomic statement (`INSERT ... ON CONFLICT`). The data has a fixed shape, so a
document database would add little.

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

The dashed relationships are logical only, not foreign keys.

- **One schema per service, one database.** Each service owns its tables and migrations (Alembic, run
  at startup), without the cost of running a separate database server for each.
- **No foreign keys between services.** They would tie the services' schemas and deployments together.
  Instead, data is kept consistent through events, so copies can be briefly out of date.
- **Indexes follow the queries:** nominations by night and by user, votes by night and nomination.

## Known limitations

- Data is saved before its event is published. If publishing fails, the request still succeeds but the
  event is lost. A transactional outbox would close that gap.
- PostgreSQL and RabbitMQ are shared and run as single replicas, so an outage in either affects several
  services at once.
- Withdrawing a nomination does not remove votes already cast for it, so they still count in the totals.
- `nomination-service` does not check that the `night_id` it receives exists.
- The voting deadline is only displayed in the frontend. The API accepts votes after it.
