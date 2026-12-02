"""add session_type to results and laps

Revision ID: dff44458766d
Revises: 3f8c1a7d2b94
Create Date: 2026-11-25 08:49:36.648591

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'dff44458766d'
down_revision: Union[str, Sequence[str], None] = '3f8c1a7d2b94'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("ALTER TABLE fact_lap_summary ADD COLUMN IF NOT EXISTS session_type VARCHAR")
    op.execute("UPDATE fact_session_result SET session_type = 'Race' WHERE session_type IS NULL")
    op.execute("UPDATE fact_lap_summary SET session_type = 'Race' WHERE session_type IS NULL")
    op.alter_column("fact_session_result", "session_type",
                    existing_type=sa.String(), nullable=False)
    op.alter_column("fact_lap_summary", "session_type", existing_type=sa.String(), nullable=False)

    op.execute("ALTER TABLE fact_session_result DROP CONSTRAINT IF EXISTS uq_result_driver_race")
    op.execute("ALTER TABLE fact_session_result DROP CONSTRAINT IF EXISTS uq_result_driver_race_session")

    op.create_unique_constraint(
        "uq_result_driver_race_session", "fact_session_result",
        ["driver_id", "race_id", "session_type"])

    op.execute("ALTER TABLE fact_lap_summary DROP CONSTRAINT IF EXISTS uq_lap")
    op.execute("ALTER TABLE fact_lap_summary DROP CONSTRAINT IF EXISTS uq_lap_session")

    op.create_unique_constraint(
        "uq_lap_session", "fact_lap_summary",
        ["driver_id", "race_id", "session_type", "lap_number"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("uq_lap_session", "fact_lap_summary", type_="unique")
    op.drop_constraint("uq_result_driver_race_session", "fact_session_result", type_="unique")
    op.create_unique_constraint("uq_lap", "fact_lap_summary", [
                                "driver_id", "race_id", "lap_number"])
    op.create_unique_constraint("uq_result_driver_race",
                                "fact_session_result", ["driver_id", "race_id"])

    op.alter_column("fact_session_result", "session_type", existing_type=sa.String(), nullable=True)

    op.drop_column("fact_lap_summary", "session_type")
