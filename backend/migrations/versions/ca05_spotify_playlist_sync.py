"""add private Spotify playlist sync and track corrections"""

import sqlalchemy as sa
from alembic import op

revision = "ca05_spotify_playlist_sync"
down_revision = "ca04_playlists"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "playlist_spotify_sync",
        sa.Column(
            "playlist_id",
            sa.Integer(),
            sa.ForeignKey("playlist.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("remote_playlist_id", sa.String(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("track_count", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.JSON(), nullable=False),
    )
    op.create_table(
        "spotify_track_correction",
        sa.Column("item_id", sa.String(), primary_key=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("spotify_track_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("spotify_track_correction")
    op.drop_table("playlist_spotify_sync")
