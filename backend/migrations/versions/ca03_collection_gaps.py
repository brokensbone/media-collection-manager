"""Cache audio summaries and keep upgrade decisions independently of catalogue refreshes."""

import sqlalchemy as sa
from alembic import op

revision = "ca03_collection_gaps"
down_revision = "ca02_collection_health"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("beets_album_cache", sa.Column("mb_artist_id", sa.String(), nullable=True))
    op.add_column("beets_album_cache", sa.Column("audio", sa.JSON(), nullable=True))
    op.create_table(
        "upgrade_decision",
        sa.Column("beets_id", sa.String(), primary_key=True),
        sa.Column("artist", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("upgrade_decision")
    op.drop_column("beets_album_cache", "mb_artist_id")
    op.drop_column("beets_album_cache", "audio")
