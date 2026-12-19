"""Keep a recovery snapshot during music imports and cache album health findings."""

import sqlalchemy as sa
from alembic import op

revision = "ca02_collection_health"
down_revision = "ca01_year_ranking"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pending_import", sa.Column("before_ids", sa.JSON(), nullable=True))
    op.add_column("beets_album_cache", sa.Column("health", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("beets_album_cache", "health")
    op.drop_column("pending_import", "before_ids")
