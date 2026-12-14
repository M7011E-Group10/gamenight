"""create votes table

Revision ID: 0001
Revises:
Create Date: 2026-12-07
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
        "votes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("night_id", sa.String(100), nullable=False),
        sa.Column("nomination_id", sa.Uuid(), nullable=False),
        sa.Column("voter_id", sa.String(100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("night_id", "voter_id", name="uq_votes_night_voter"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_votes_night_nomination",
        "votes",
        ["night_id", "nomination_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("votes", schema=SCHEMA)
