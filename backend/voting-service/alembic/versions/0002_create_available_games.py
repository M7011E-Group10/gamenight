"""create available_games table

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.config import settings

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = settings.db_schema


def upgrade() -> None:
    op.create_table(
        "available_games",
        sa.Column("nomination_id", sa.Uuid(), primary_key=True),
        sa.Column("night_id", sa.String(100), nullable=False),
        sa.Column("steam_app_id", sa.Integer(), nullable=True),
        sa.Column("game_name", sa.String(300), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_available_games_night",
        "available_games",
        ["night_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("available_games", schema=SCHEMA)
