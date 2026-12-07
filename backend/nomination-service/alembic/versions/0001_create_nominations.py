"""create nominations table

Revision ID: 0001
Revises:
Create Date: 2026-12-06
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.config import settings

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = settings.db_schema


def upgrade() -> None:
    op.create_table(
        "nominations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("night_id", sa.String(100), nullable=False),
        sa.Column("steam_app_id", sa.Integer(), nullable=False),
        sa.Column("game_name", sa.String(300), nullable=False),
        sa.Column("image_url", sa.String(500), nullable=True),
        sa.Column("nominated_by", sa.String(100), nullable=False),
        sa.Column("nominated_by_name", sa.String(200), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("night_id", "steam_app_id", name="uq_nominations_night_game"),
        schema=SCHEMA,
    )
    op.create_index("ix_nominations_night_id", "nominations", ["night_id"], schema=SCHEMA)
    op.create_index(
        "ix_nominations_nominated_by", "nominations", ["nominated_by"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_table("nominations", schema=SCHEMA)
