"""repair available_games table

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19
"""

from typing import Sequence, Union

from alembic import op
from app.config import settings

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    schema = settings.db_schema.replace('"', '""')
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".available_games (
            nomination_id UUID PRIMARY KEY,
            night_id VARCHAR(100) NOT NULL,
            steam_app_id INTEGER,
            game_name VARCHAR(300),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        f"""
        CREATE INDEX IF NOT EXISTS ix_available_games_night
        ON "{schema}".available_games (night_id)
        """
    )


def downgrade() -> None:
    pass
