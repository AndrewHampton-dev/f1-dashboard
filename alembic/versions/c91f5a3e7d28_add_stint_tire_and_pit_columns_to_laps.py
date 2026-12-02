"""add stint, tire life, fresh tire and pit times to laps

Revision ID: c91f5a3e7d28
Revises: b27d4e91c6a3
Create Date: 2026-11-30 12:00:00.000000

What the Tire & Pit Strategy page needs from each lap:
  stint            which set of tyres this lap was driven on (1, 2, 3...)
  tire_life        how many laps that set had done, as FastF1 counts them
  fresh_tire       whether the set was new when it was fitted
  pit_in_time_ms   when the driver entered the pit lane (ms since the session started)
  pit_out_time_ms  when the driver left it again

All nullable, because laps loaded before this revision have no values until
"python -m backend.backfill_lap_details" has been run.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c91f5a3e7d28'
down_revision: Union[str, Sequence[str], None] = 'b27d4e91c6a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('fact_lap_summary', sa.Column('stint', sa.Integer(), nullable=True))
    op.add_column('fact_lap_summary', sa.Column('tire_life', sa.Integer(), nullable=True))
    op.add_column('fact_lap_summary', sa.Column('fresh_tire', sa.Boolean(), nullable=True))
    op.add_column('fact_lap_summary', sa.Column('pit_in_time_ms', sa.Float(), nullable=True))
    op.add_column('fact_lap_summary', sa.Column('pit_out_time_ms', sa.Float(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('fact_lap_summary', 'pit_out_time_ms')
    op.drop_column('fact_lap_summary', 'pit_in_time_ms')
    op.drop_column('fact_lap_summary', 'fresh_tire')
    op.drop_column('fact_lap_summary', 'tire_life')
    op.drop_column('fact_lap_summary', 'stint')
