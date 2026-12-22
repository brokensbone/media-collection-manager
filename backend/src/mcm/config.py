from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """The environment contract (SPEC §8a). All from env (MCM_*) or a .env file."""

    model_config = SettingsConfigDict(env_prefix="MCM_", env_file=".env", extra="ignore")

    # Storage
    database_url: str = "postgresql+psycopg://localhost:5432/mcm"

    # Optional: serve the built frontend (SPA) from this directory at `/`, so a single
    # container can serve both UI and API on one origin (D10). Empty = API only (dev uses Vite).
    static_dir: str = ""

    # beets seam (§5): beets is bundled and reads `BEETSDIR` from the environment (set by the
    # deploy to the mounted beets directory) for its config + library. No app setting needed.

    # Spotify (§8c). Base URLs are overridable so E2E can point at a stub (§14).
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_redirect_uri: str = "http://127.0.0.1:8000/auth/spotify/callback"
    # library-modify: Save/Want (§6b). playlist-modify-private: Spotify playlist sync.
    spotify_scopes: str = "user-library-read user-library-modify playlist-modify-private"
    spotify_accounts_url: str = "https://accounts.spotify.com"
    spotify_api_url: str = "https://api.spotify.com/v1"
    # Country for artist-album lookups (§6b). Without it Spotify returns per-market duplicate
    # album ids, so an old release resurfaces as "new"; it also filters to what you can play.
    spotify_market: str = "GB"

    # Re-auth countdown (§8c): refresh tokens expire ~6 months after authorization.
    reauth_lifetime_days: int = 183
    reauth_warn_days: int = 21

    # Where to send the browser after a successful callback.
    frontend_url: str = "/"

    # Ingest (§4/§4b): poll interval and the cover-art size to keep.
    saves_poll_seconds: int = 3600
    art_target_px: int = 300

    # Crates (§2): soft cap on a box's loose (direct) record count — a UI nudge to split, never
    # a hard gate. Tunable.
    crate_soft_cap: int = 50
    autofile_model: str = "jev-1.14.0"

    # Telegram worklist. The worker uses long polling only when both values are set: no inbound
    # HTTP endpoint is exposed. `telegram_worklist_chat_ids` is a comma-separated allow-list of
    # numeric Telegram chat ids, rather than a broad "anyone who finds the bot" switch.
    telegram_bot_token: str = ""
    telegram_worklist_chat_ids: str = ""
    telegram_worklist_poll_seconds: int = 5

    # Verdict / Decide (§6a): snooze duration, plus the "listened" (play-history) hint thresholds.
    verdict_snooze_days: int = 14
    verdict_listened_tracks: int = 4
    verdict_listened_days: int = 3

    # Play-history polling (§4a).
    recently_played_poll_seconds: int = 1800

    # Artist-watch / new releases (§6b).
    artist_watch_poll_seconds: int = 86400

    # Notifications (§8d, D13). Empty webhook = disabled; Slack-compatible {"text": ...}.
    notification_webhook_url: str = ""
    notify_triage_threshold: int = 10
    alerts_poll_seconds: int = 3600

    # Transmission auto-land (§12, D14). Empty rpc url = disabled. Files are pulled off the
    # seedbox with rsync-over-SSH into the local inbox; imports COPY (never move) so seeding
    # is safe. RPC (control/metadata) and SSH (file bytes) are two distinct credentials.
    transmission_rpc_url: str = ""
    transmission_user: str = ""
    transmission_password: str = ""
    transmission_ssh_host: str = ""
    transmission_ssh_port: int = 22
    transmission_ssh_user: str = ""
    transmission_ssh_key: str = ""  # path to the private key rsync's ssh should use
    # Max seconds for a single torrent's rsync off the seedbox. Generous by default: a multi-GB
    # film over a slow seedbox link can take hours, and the old 30-min cap failed them outright.
    # Imports run one at a time, so a very large transfer does hold up the queue behind it.
    transmission_transfer_timeout_seconds: int = 21600  # 6 hours
    import_inbox_path: str = "/inbox"
    # An optional deploy-owned override for beets' media destination. This is kept separate from
    # BEETSDIR (which owns config.yaml and library.db) because a migrated config can retain an
    # obsolete absolute `directory:` path.
    beets_directory: str = ""
    # MPD's music root. The radio catalogue stores only paths relative to this directory.
    music_dir: str = ""
    # A one-time source prefix retained in an existing Beets DB after the music tree moved.
    # The worker may translate this prefix to music_dir while producing its read-only MPD cache;
    # it does not alter Beets records or make the path visible through the API.
    legacy_music_dir: str = ""
    # Radio playback is deliberately opt-in: a worker only contacts MPD when its deployment
    # supplies a host.
    mpd_host: str = ""
    mpd_port: int = 6600
    # Independent, opt-in destination for dated programmes. Credentials are worker-only.
    navidrome_url: str = ""
    navidrome_api_key: str = ""
    navidrome_username: str = ""
    navidrome_password: str = ""
    navidrome_poll_seconds: int = 60
    # Optional prefix in Subsonic song paths, stripped before exact relative-path matching.
    navidrome_path_prefix: str = ""
    navidrome_music_folder_id: str = ""
    spotify_sync_poll_seconds: int = 60
    radio_timezone: str = "Europe/London"
    # The Tasks view shows completed imports (imported/skipped) from this many days back; older
    # completed imports live in the archive (reached from Tasks), not the default task list.
    import_completed_window_days: int = 3
    transmission_poll_seconds: int = 3600
    import_match_threshold: float = 0.5  # string-matcher fallback, used when no judge
    # Judgement-based matching (§12). Empty key = disabled, and detection falls back to the
    # string matcher. Retrieval hands the judge this many candidates; a verdict below
    # min-confidence is treated as no match and lands in the tail for a hand-import.
    typesafe_api_key: str = ""
    typesafe_model: str = ""
    match_candidates: int = 12
    match_min_confidence: float = 0.6
    # The same key also decides which MusicBrainz release group an album is (§5). With a
    # judge the text search widens to the leading artist, which finds albums the quoted
    # full credit cannot; without one it keeps the narrow search and the score gate.
    resolution_min_probability: float = 0.6
    import_process_seconds: int = 30  # how often the worker imports queued acquisitions
    tv_root: str = ""
    film_root: str = ""
    workspace_root: str = ""

    # Watch-dir import (§13, D15). Empty path = disabled. Bandcamp zips / dropped folders are
    # scanned, matched by embedded tags, and one-click imported; the drop is ours, so it's
    # disposed after import (archive default / delete / leave).
    watchdir_path: str = ""
    watchdir_poll_seconds: int = 300
    watchdir_settle_seconds: int = 60  # skip drops modified more recently (still copying)
    watchdir_disposition: str = "archive"  # archive | delete | leave
    watchdir_archive_subdir: str = "done"

    # MusicBrainz resolution (§5, §11). Base URL overridable for tests/E2E (§14).
    musicbrainz_url: str = "https://musicbrainz.org/ws/2"
    musicbrainz_user_agent: str = (
        "media-collection-manager/0.1 ( https://github.com/brokensbone/media-collection-manager )"
    )
    musicbrainz_min_interval: float = 2.0  # MB asks for <= 1 req/sec; stay well under it (~0.5/s)
    musicbrainz_text_min_score: int = 90  # Tier-3 fuzzy accept threshold
    resolution_max_per_run: int = 100  # cap MB lookups per reconcile (cold-start politeness)
    # Exponential backoff for the MB-absent tail (§11): after each "no match" an album waits
    # base * 2**attempts (capped) before it's re-checked, so a release MB simply doesn't have
    # isn't re-queried every hourly reconcile forever — it decays from hourly to ~weekly.
    resolution_backoff_base_seconds: int = 3600  # first retry ~1h after a miss
    resolution_backoff_cap_seconds: int = 604800  # never wait more than ~1 week
    # Abort a resolution pass after this many consecutive "couldn't reach MusicBrainz" errors:
    # MB is down/throttling, so stop hammering it (and the log) and retry next reconcile.
    resolution_error_circuit_break: int = 8
