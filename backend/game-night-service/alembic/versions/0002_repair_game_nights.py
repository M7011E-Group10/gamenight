"""repair game_nights table if an older schema version is incomplete

Revision ID: 0002
Revises: 84fedc3806dc
Create Date: 2026-12-19
"""

from typing import Sequence, Union

from alembic import op
from app.config import settings

revision: str = "0002"
down_revision: Union[str, None] = "84fedc3806dc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    schema = settings.db_schema.replace('"', '""')
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS "{schema}".game_nights (
            id UUID PRIMARY KEY,
            title VARCHAR(200) NOT NULL,
            date TIMESTAMPTZ NOT NULL,
            location VARCHAR(300),
            host VARCHAR(150),
            description TEXT,
            created_at TIMESTAMPTZ NOT NULL
        )
        """
    )


def downgrade() -> None:
    pass
