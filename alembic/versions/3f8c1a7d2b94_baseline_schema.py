"""baseline schema

The whole database as it was just before the next revision (dff44458766d) ran:
five tables, with the old session_type rules (nullable on results, missing on laps).

This single revision replaces the earlier auto-generated ones. Those could not be run on an
empty database (the first one dropped a table that only the original dev database had),
so a fresh clone could not build its schema with "alembic upgrade head".

Revision ID: 3f8c1a7d2b94
Revises:
Create Date: 2026-11-27 20:34:48

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3f8c1a7d2b94'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('dim_Constructor',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('dim_drivers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('driver_ref', sa.String(), nullable=False),
    sa.Column('code', sa.String(length=3), nullable=True),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('full_name', sa.String(), nullable=False),
    sa.Column('nationality', sa.String(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_dim_drivers_code'), 'dim_drivers', ['code'], unique=True)
    op.create_index(op.f('ix_dim_drivers_driver_ref'), 'dim_drivers', ['driver_ref'], unique=True)
    op.create_index(op.f('ix_dim_drivers_id'), 'dim_drivers', ['id'], unique=False)
    op.create_table('dim_races',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('season', sa.Integer(), nullable=False),
    sa.Column('circuit_name', sa.String(), nullable=False),
    sa.Column('round_num', sa.Integer(), nullable=False),
    sa.Column('race_name', sa.String(), nullable=False),
    sa.Column('event_date', sa.Date(), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('season', 'round_num', name='uq_race_season_round')
    )
    op.create_index(op.f('ix_dim_races_id'), 'dim_races', ['id'], unique=False)
    op.create_index(op.f('ix_dim_races_season'), 'dim_races', ['season'], unique=False)
    op.create_table('fact_lap_summary',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('driver_id', sa.Integer(), nullable=False),
    sa.Column('race_id', sa.Integer(), nullable=False),
    sa.Column('lap_number', sa.Integer(), nullable=False),
    sa.Column('lap_time_ms', sa.Float(), nullable=True),
    sa.Column('sector1_time_ms', sa.Float(), nullable=True),
    sa.Column('sector2_time_ms', sa.Float(), nullable=True),
    sa.Column('sector3_time_ms', sa.Float(), nullable=True),
    sa.Column('tire_compound', sa.String(), nullable=True),
    sa.ForeignKeyConstraint(['driver_id'], ['dim_drivers.id'], ),
    sa.ForeignKeyConstraint(['race_id'], ['dim_races.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('driver_id', 'race_id', 'lap_number', name='uq_lap')
    )
    op.create_index(op.f('ix_fact_lap_summary_id'), 'fact_lap_summary', ['id'], unique=False)
    op.create_table('fact_session_result',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('driver_id', sa.Integer(), nullable=False),
    sa.Column('race_id', sa.Integer(), nullable=False),
    sa.Column('team_id', sa.Integer(), nullable=False),
    sa.Column('grid_position', sa.Integer(), nullable=True),
    sa.Column('position_finished', sa.Integer(), nullable=True),
    sa.Column('points_scored', sa.Float(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('session_type', sa.String(), nullable=True),
    sa.ForeignKeyConstraint(['driver_id'], ['dim_drivers.id'], ),
    sa.ForeignKeyConstraint(['race_id'], ['dim_races.id'], ),
    sa.ForeignKeyConstraint(['team_id'], ['dim_Constructor.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('driver_id', 'race_id', name='uq_result_driver_race')
    )
    op.create_index(op.f('ix_fact_session_result_id'), 'fact_session_result', ['id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_fact_session_result_id'), table_name='fact_session_result')
    op.drop_table('fact_session_result')
    op.drop_index(op.f('ix_fact_lap_summary_id'), table_name='fact_lap_summary')
    op.drop_table('fact_lap_summary')
    op.drop_index(op.f('ix_dim_races_season'), table_name='dim_races')
    op.drop_index(op.f('ix_dim_races_id'), table_name='dim_races')
    op.drop_table('dim_races')
    op.drop_index(op.f('ix_dim_drivers_id'), table_name='dim_drivers')
    op.drop_index(op.f('ix_dim_drivers_driver_ref'), table_name='dim_drivers')
    op.drop_index(op.f('ix_dim_drivers_code'), table_name='dim_drivers')
    op.drop_table('dim_drivers')
    op.drop_table('dim_Constructor')
