"""ensure the complete game_nights schema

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
        CREATE TABLE IF NOT EXISTS "{schema}".game_nights (
            id UUID PRIMARY KEY,
            title VARCHAR(200) NOT NULL,
            date TIMESTAMPTZ NOT NULL,
            location VARCHAR(300),
            host VARCHAR(150),
            description TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(f'ALTER TABLE "{schema}".game_nights ALTER COLUMN created_at SET DEFAULT NOW()')
    op.execute(f'ALTER TABLE "{schema}".game_nights ADD COLUMN IF NOT EXISTS location VARCHAR(300)')
    op.execute(f'ALTER TABLE "{schema}".game_nights ADD COLUMN IF NOT EXISTS host VARCHAR(150)')
    op.execute(f'ALTER TABLE "{schema}".game_nights ADD COLUMN IF NOT EXISTS description TEXT')
    op.execute(
        f'ALTER TABLE "{schema}".game_nights '
        "ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"
    )


def downgrade() -> None:
    pass
