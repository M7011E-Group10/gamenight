# Our database tables

This page shows the tables we use to store game nights, nominations, and votes. They live in one PostgreSQL database, with a separate schema for each service. IDs that connect data owned by different services are references in the application, not PostgreSQL foreign keys.

## Diagram

![Diagram of the GameNight database tables](database-diagram.png)

The names in the diagram show which service owns each table. For example, `NOMINATIONS_NOMINATION` is owned by the nomination service. `KEYCLOAK_IDENTITY` is shown to explain where a user's ID comes from; it is not a table in our database. `VOTES_AVAILABLE_GAME` is a copy of nomination details kept by the voting service so it can check votes quickly. The nomination service's `nominations` table remains the original record.

The diagram labels links between services as logical references. They are not foreign keys in PostgreSQL. The two rules that use more than one column are listed under their tables: `uq_nominations_night_game` and `uq_votes_night_voter`.

## Tables and columns

### `nights.game_nights`

This table belongs to the game-night service and lives in the `nights` schema.

| Column | PostgreSQL type | Null? | Key/default | Purpose |
|---|---|---:|---|---|
| `id` | `UUID` | No | Primary key; generated UUID | Stable game-night identifier |
| `title` | `VARCHAR(200)` | No | — | Display title |
| `date` | `TIMESTAMP WITH TIME ZONE` | No | — | Scheduled date and time |
| `location` | `VARCHAR(300)` | Yes | — | Optional location |
| `host` | `VARCHAR(150)` | Yes | — | Optional proposing/hosting user name |
| `description` | `TEXT` | Yes | — | Optional description |
| `created_at` | `TIMESTAMP WITH TIME ZONE` | No | Application supplies UTC time | Record creation time |

The `id` primary key identifies each game night. There are no other indexes or uniqueness rules on this table.

### `nominations.nominations`

This table belongs to the nomination service.

| Column | PostgreSQL type | Null? | Key/default | Purpose |
|---|---|---:|---|---|
| `id` | `UUID` | No | Primary key; generated UUID | Nomination identifier |
| `night_id` | `VARCHAR(100)` | No | Logical reference to `game_nights.id` | Owning game night |
| `steam_app_id` | `INTEGER` | No | Part of unique constraint | Steam catalog identifier |
| `game_name` | `VARCHAR(300)` | No | — | Resolved game name |
| `image_url` | `VARCHAR(500)` | Yes | — | Optional game image URL |
| `nominated_by` | `VARCHAR(100)` | No | — | User subject from the identity token |
| `nominated_by_name` | `VARCHAR(200)` | Yes | — | Optional display name |
| `created_at` | `TIMESTAMP WITH TIME ZONE` | No | Database default `now()` | Nomination creation time |

The table has these keys and indexes:

- Primary key: `id`.
- `uq_nominations_night_game` makes sure the same Steam game cannot be nominated twice for one game night.
- `ix_nominations_night_id` helps find nominations for a game night.
- `ix_nominations_nominated_by` helps find nominations by the user who suggested them.

### `votes.votes`

This table belongs to the voting service.

| Column | PostgreSQL type | Null? | Key/default | Purpose |
|---|---|---:|---|---|
| `id` | `UUID` | No | Primary key; generated UUID | Vote record identifier |
| `night_id` | `VARCHAR(100)` | No | Logical reference to a game night | Voting context |
| `nomination_id` | `UUID` | No | Logical reference to a nomination | Selected game |
| `voter_id` | `VARCHAR(100)` | No | Keycloak token subject | Voter identity |
| `created_at` | `TIMESTAMP WITH TIME ZONE` | No | Database default `now()` | First vote time |
| `updated_at` | `TIMESTAMP WITH TIME ZONE` | No | Database default `now()` | Most recent vote update time |

The table has these keys and indexes:

- Primary key: `id`.
- `uq_votes_night_voter` allows only one vote per user for each game night. Changing a vote updates that row instead of adding another one.
- `ix_votes_night_nomination` helps count votes for nominations at a game night.

### `votes.available_games`

This table belongs to the voting service. It is updated from nomination events, so the voting service can check a nomination without asking the nomination service on every vote.

| Column | PostgreSQL type | Null? | Key/default | Purpose |
|---|---|---:|---|---|
| `nomination_id` | `UUID` | No | Primary key | Nomination identifier from the event |
| `night_id` | `VARCHAR(100)` | No | Logical reference to a game night | Night associated with the nomination |
| `steam_app_id` | `INTEGER` | Yes | — | Optional Steam catalog identifier |
| `game_name` | `VARCHAR(300)` | Yes | — | Optional resolved game name |
| `created_at` | `TIMESTAMP WITH TIME ZONE` | No | Database default `now()` | Projection record creation time |

The `ix_available_games_night` index helps find games for a particular night. The data comes from nomination events, so it can briefly lag behind the nomination service. It is not the original nomination record.

## How the tables are connected

- A game night can have many nominations. `nominations.night_id` stores the game-night ID.
- A game night can have many votes. `votes.night_id` stores the game-night ID.
- A nomination can receive votes. `votes.nomination_id` stores the nomination ID.
- A user can vote in several game nights, but `uq_votes_night_voter` limits them to one vote in each night.
- A nomination can have one matching row in `available_games`, because `nomination_id` is that table's primary key. That row may not be there yet while an event is waiting to be processed, or after the nomination has been withdrawn.

We do not use foreign keys between services. Each service manages its own tables, and foreign keys across them would make it harder to change or deploy one service independently. Instead, services pass IDs in requests and events. Before saving a vote, the voting service checks that the nomination belongs to the game night in the request.

## Where the schema is defined

These files define the database tables:

- `backend/game-night-service/app/models.py` and its Alembic migrations.
- `backend/nomination-service/app/models.py` and its Alembic migrations.
- `backend/voting-service/app/models.py` and its Alembic migrations.

If we change a model or migration, we should update this page and the [database design](database-design.md) too.