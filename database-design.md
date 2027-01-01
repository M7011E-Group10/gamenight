# Why we use PostgreSQL

## Our choice

We use PostgreSQL 16 to store game nights, nominations, and votes. It is used both in our local Docker Compose setup and in our Kubernetes deployment. Our Python services use SQLAlchemy to work with the database, and Alembic to apply schema changes.

PostgreSQL fits this project because the data has a clear structure and rules that the database can help enforce:

- Each game night has a title and date, and can also have a location and description.
- The same game cannot be nominated twice for one game night.
- Each user can have one vote per game night. If they change their choice, we update their existing vote.
- We count votes for each nominated game at each game night.

These rules are backed by PostgreSQL features such as tables, transactions, primary keys, unique constraints, and indexes. We use timestamps with time zones so that scheduled dates and record times are unambiguous.

## How the database is organized

The three services that save application data share one PostgreSQL database.
Each has its own schema:

| Service | Schema | Owned data |
|---|---|---|
| Game-night service | `nights` | Game-night records |
| Nomination service | `nominations` | Game nominations |
| Voting service | `votes` | Votes and its local nomination read model |

This keeps each service's tables and database changes separate. The services still share the same PostgreSQL server, so they also share its availability.

The live-update service does not save its event buffer in PostgreSQL. It reads events from RabbitMQ and keeps a limited replay buffer in memory. That buffer is temporary and is cleared when the service restarts. Keycloak manages user identity; it does not store our game nights, nominations, or votes.

## How services refer to each other's data

Each service owns its tables and changes them through its own migrations. Some columns refer to records owned by another service: `night_id` identifies a game night, and `nomination_id` identifies a nomination. These are stored as IDs, but they are not PostgreSQL foreign keys.

This avoids linking one service's database changes to another service's tables. The trade-off is that PostgreSQL cannot check these cross-service references itself. Instead, the voting service checks that a nomination is available for the selected game night. It normally uses its local `available_games` table, which is updated from nomination events, and can contact the nomination service as a fallback when configured. Since events take time to arrive, the local table may briefly be behind.

## Database changes

Alembic migration files describe changes to each service's tables. When configured, a service applies its migrations when it starts. The `DB_SCHEMA` setting tells each service which schema to use in the shared database.

The tables, columns, and constraints are listed in [database-schema.md](database-schema.md). The SQLAlchemy models and Alembic migrations under each backend service define the actual database structure.