"""add classified_position to results

Revision ID: b27d4e91c6a3
Revises: dff44458766d
Create Date: 2026-11-28 12:00:00.000000

FastF1's official classification for each result: a number, or R / N / D / E / W / F.
Nullable, because rows loaded before this revision have no value until
"python -m backend.backfill_classified_position" has been run.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b27d4e91c6a3'
down_revision: Union[str, Sequence[str], None] = 'dff44458766d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('fact_session_result', sa.Column('classified_position', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('fact_session_result', 'classified_position')
