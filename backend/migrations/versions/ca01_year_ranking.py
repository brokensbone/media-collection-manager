"""Persist yearly album rankings."""
import sqlalchemy as sa
from alembic import op

revision = "ca01_year_ranking"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table("year_ranking", sa.Column("year", sa.Integer, primary_key=True), sa.Column("album_ids", sa.JSON, nullable=False), sa.Column("list_length", sa.Integer, nullable=False))

def downgrade() -> None:
    op.drop_table("year_ranking")
