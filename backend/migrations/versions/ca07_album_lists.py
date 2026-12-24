"""album lists"""

import sqlalchemy as sa
from alembic import op

revision = "ca07_album_lists"
down_revision = "ca06_dirty_playlists"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "album_list",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("source_url", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "album_list_item",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "list_id",
            sa.Integer(),
            sa.ForeignKey("album_list.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("artist", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("spotify", sa.JSON(), nullable=True),
        sa.Column("mb_releasegroup_id", sa.String(), nullable=True),
        sa.Column("suggestion", sa.JSON(), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("album_list_item")
    op.drop_table("album_list")
