"""record playlist edits, and which edit each destination last synced"""

import sqlalchemy as sa
from alembic import op

revision = "ca06_dirty_playlists"
down_revision = "ca05_spotify_playlist_sync"
branch_labels = None
depends_on = None

TABLES = ("playlist_navidrome_sync", "playlist_spotify_sync")


def upgrade() -> None:
    op.add_column(
        "playlist",
        sa.Column(
            "edited_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    for table in TABLES:
        op.add_column(table, sa.Column("synced_edit", sa.DateTime(timezone=True), nullable=True))
        # Anything pending or failed is left without a synced edit, which makes it dirty.
        op.execute(
            f"UPDATE {table} SET synced_edit = playlist.edited_at FROM playlist "
            f"WHERE playlist.id = {table}.playlist_id AND {table}.status = 'synced'"
        )
        op.drop_column(table, "status")
    op.drop_column("playlist_spotify_sync", "revision")
    op.add_column(
        "playlist_spotify_sync",
        sa.Column("corrected_at", sa.DateTime(timezone=True), nullable=True),
    )
    # These jobs are gone. Their last heartbeats would look like stalled jobs in the metrics.
    op.execute("DELETE FROM job_run WHERE job IN ('navidrome', 'spotify_playlists')")


def downgrade() -> None:
    op.drop_column("playlist_spotify_sync", "corrected_at")
    op.add_column(
        "playlist_spotify_sync",
        sa.Column("revision", sa.Integer(), server_default="0", nullable=False),
    )
    op.alter_column("playlist_spotify_sync", "revision", server_default=None)
    for table in TABLES:
        op.add_column(table, sa.Column("status", sa.String(), nullable=True))
        op.execute(
            f"UPDATE {table} SET status = CASE WHEN NOT enabled THEN 'disabled' "
            "WHEN synced_edit = playlist.edited_at THEN 'synced' ELSE 'pending' END "
            f"FROM playlist WHERE playlist.id = {table}.playlist_id"
        )
        op.alter_column(table, "status", nullable=False)
        op.drop_column(table, "synced_edit")
    op.drop_column("playlist", "edited_at")
