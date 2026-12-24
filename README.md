# Media Collection Manager

Media Collection Manager is a self-hosted music want-list: it tracks albums you save,
compares them with a beets library, and provides queues for deciding, acquiring, and
importing records.

The application is intended for a private, single-user deployment. It has no built-in
authentication or authorisation; put it behind an appropriate access-control layer before
making an instance reachable by anyone else.

## Nix

The flake is the supported upstream packaging interface. It exposes these packages:

- `mcm-api` — serves the API and bundled SPA. It listens on 127.0.0.1:8000 by default;
  set `MCM_HOST` and `MCM_PORT` to override that.
- `mcm-worker` — runs scheduled polling, import work, and (when an MPD host is configured)
  weekday radio loading at 07:00 and playback at 09:00 Europe/London.
- `mcm-migrate` — runs Alembic, e.g. `mcm-migrate upgrade head`.
- `frontend` and `backend` — separately consumable build outputs.
- `image` — an OCI image whose default command is `mcm-api`.

`mcm-api` supplies the packaged SPA through `MCM_STATIC_DIR` unless the deployment
sets that variable itself. Runtime configuration remains environment-based; see
[`deploy/local/.env.example`](deploy/local/.env.example) for the available settings. A host
integration should run migrations before the API and worker, and manage all credentials outside
the Nix store.

Radio programmes with no session start times are for on-demand listening, such as
Navidrome train playlists. The weekday MPD load and play jobs skip those programmes;
include a session start time to opt a programme into scheduled office playback.
Navidrome selection and sync remain independent of session start times.

`GET /radio/schedules/{date}/spotify/preview` reports which of a programme's tracks can be found
on Spotify. Each track is `matched`, `ambiguous` or `missing`, with a reason. It looks in the
album's linked Spotify album first, then searches. It changes nothing in MCM or on Spotify, and
makes about one Spotify request per album, so a long programme takes a while.

## Telegram worklist

The optional worklist bot is a worker-only, long-polling integration: it opens no public webhook
or callback endpoint. Create a dedicated bot with BotFather, place its token in the deployment's
secret environment file, and set both `MCM_TELEGRAM_BOT_TOKEN` and
`MCM_TELEGRAM_WORKLIST_CHAT_IDS`. The latter is a comma-separated allow-list of numeric Telegram
chat IDs. If either is empty, the bot is disabled. Add the bot to the intended private chat and
send `/work`; it then presents one item at a time with inline buttons. The token must never be
committed or put in Nix configuration/store paths.

## Layout

- `backend/` — FastAPI service (Python 3.12, uv). Ports/adapters with a pure core (§14).
- `frontend/` — React + TypeScript SPA (Vite).
- `fixtures/beets/` — reproducible seeded beets library for tests.
- `spikes/` — throwaway spikes (D0 reconcile).

## Everything that happens goes in the activity feed

The app mostly runs unattended, so the activity feed (`GET /events`, the Activity view)
is where you find out what it did. **Anything that changes something, or that a person
asked for, emits an event** — an import started, a torrent submitted, an album resolved
or marked owned, a want dropped. One row per meaningful step, not per network call.

That means a new feature is not finished when it works; it is finished when you can see
that it worked. A response body tells whoever pressed the button, once. The feed is what
is left an hour later, and it is the only place an unattended job can speak from at all.

Emit from wherever the work happens. The feed is one log for the whole application: the
worker writes most of it, but the API process writes too, and `WorkerEventLog` is
available on both sides.

Not emitting is a decision, so say so in a comment where the work happens. Reads, polls
that found nothing, and per-item chatter inside a batch are the usual reasons — the feed
keeps a rolling window of the most recent rows, so a job that emits per item will push
everything else out of it.

## Matching downloads to albums

A finished download arrives named something like
`Sasha - Fabric 99 [FLAC] {fabric}`, and MCM has to say which album that is.
Comparing strings gets the near-misses wrong in a way no amount of tuning fixes:
`Fabric 99` and `Fabric 19` differ by one character but are different records,
while `Portishead (2008) Third [Mercury; B0011141-02]` and `Portishead — Third`
differ by most of their characters and are the same one.

So the two halves are split. `domain.match.retrieve` is deliberately loose and only
has to get the right album *somewhere* into a shortlist — measured at 98% recall in
twelve. Choosing one of them, or saying none, is a `ports.album_judge.AlbumJudge`,
implemented against TypeSafe in `adapters.typesafe_judge`.

Set `MCM_TYPESAFE_API_KEY` to enable it. Without a key the old string matcher still
runs, and it is also the fallback if the API is unreachable, so detection never loses
a download. A verdict below `MCM_MATCH_MIN_CONFIDENCE` is treated as no match and
lands in the same tail as anything unrecognised, to be hand-imported.

Matching otherwise happens once, when a download is first detected, so anything that
arrived before its album was saved stays unmatched for good. `POST /imports/rematch`
puts the Import worklist back through it — which is also how an improved matcher
reaches what an older one decided. It redoes every music download still awaiting a
decision, so a wrong match is corrected or cleared as well as a blank filled; rows
already acted on are untouched. It is bounded, because each download is a judgement
call and the whole worklist would outlive the gateway timeout, so walk it by adding
`considered` to `offset` while `remaining` is above zero:

```
curl -XPOST 'http://127.0.0.1:8000/imports/rematch?limit=50&offset=0'
```

## Resolving albums to MusicBrainz

Every album needs a MusicBrainz release-group id before ownership can be reconciled.
Barcode lookup settles most of them exactly. The text tier behind it has the same
shape as the matching above, and the same problem: Spotify joins every credited
artist with commas, so quoting the whole credit asks MusicBrainz for an artist that
does not exist there. `Alva Noto, Ryuichi Sakamoto` finds nothing, though the album
is present — credited `Alva Noto, 坂本龍一`.

Searching the leading artist alone finds it, and also finds unrelated records:
`Becker & Mukai — Spirit Only` returns a Margaret Becker hymnal at score 100. So the
wider search and the judgement are a pair, and neither is safe alone. With
`MCM_TYPESAFE_API_KEY` set, the text tier widens and a judgement picks; without one
it keeps the narrow search and the score gate, unchanged.

One thing worth knowing if you tune it. These candidate lists are short — often a
single release group against "none of these" — so `MCM_RESOLUTION_MIN_PROBABILITY`
gates on the probability of the answer, not on confidence. Confidence measures how
concentrated a distribution is, and an exact artist-and-title match against one
alternative splits 0.76/0.24: a clear answer and an unconcentrated distribution at
the same time.

## Dev

Backend (from `backend/`):
```
uv sync
uv run pytest        # tests
uv run ruff check .  # lint
uv run ruff format . # format
uv run mypy          # types
uv run uvicorn mcm.app:app --reload   # run the API
```

Frontend (from `frontend/`):
```
npm install
npm test         # tests
npm run lint     # biome
npm run typecheck
npm run dev      # dev server
```

Nix packaging (from the repository root):
```
nix fmt -- flake.nix         # format flake.nix
nix fmt -- --check flake.nix  # check formatting
```

CI (`.github/workflows/ci.yml`) runs the backend and frontend checks, Nix formatting
check, and Nix package build on every push to main and every PR.

Dependabot updates `backend/uv.lock` and `frontend/package-lock.json`, and neither
needs a matching change in `flake.nix`. The Nix package does not read `uv.lock`: it
takes Python dependencies from nixpkgs plus the overrides in `flake.nix`, and its
build fails if one is older than a minimum in `pyproject.toml`. So Dependabot leaves
those minimums alone; raise one by hand, together with the override that satisfies
it, then run `uv lock`. CI uses `uv sync --locked`, so a stale lockfile fails.

## Crate autofile

Each album row in Crates has an **Autofile** button. It opens a suggestion modal;
**Accept move** files the album, and **Dismiss** leaves it in place. The modal shows
probabilities at each level, alternative choices and any sourced album description.
A low probability is flagged for review; no automatic probability threshold has been
calibrated yet. Acquisition-time autofiling is not enabled in this iteration.

`AutofileService.suggest(beets_id, trigger="manual")` is the reusable entry point.
It snapshots the hierarchy and owned catalogue, enriches album metadata with a
best-effort Bandcamp lookup, and asks Jev one independent Choice question per
branching node in a single request. Code follows the selected path from the root.
Bandcamp discovery uses search results or a conventional artist/album URL candidate;
the returned page must match both artist and title before its description/tags are
used. Missing descriptions are recorded explicitly and routing uses catalogue context.
There is no web-search agent or generated album summary in the runtime path.

Configure `MCM_TYPESAFE_API_KEY`; `MCM_AUTOFILE_MODEL` defaults to `jev-1.14.0`.
`MCM_CRATE_SOFT_CAP` (default 50) is enforced as a destination limit for autofile.
The API does not create crates automatically. Apply migrations before starting it.

The `autofile_run` table retains each attempt independently of the rolling activity
feed: trigger, album/source snapshot, prompt version, model, exact request/response,
evidence URLs/text/timestamps, route probabilities, error, and final accept/dismiss
outcome and timestamps. The request is saved before calling Jev. Runs left `running`
after an API process interruption remain visible in history. Start a fresh attempt
to retry; an old run never moves anything on its own.

API:

- `POST /crates/autofile` with `{"beets_id":"792"}` creates and returns a saved suggestion.
- `GET /crates/autofile?beets_id=792` returns the latest 50 attempts, newest first.
- `GET /crates/autofile/{run_id}` retrieves a complete attempt.
- `POST /crates/autofile/{run_id}/accept` atomically moves the album and marks it accepted.
- `POST /crates/autofile/{run_id}/dismiss` records dismissal without moving anything.

Acceptance rechecks membership, album identity, the hierarchy, leaf status and capacity.
Stale suggestions return 409 and require a fresh run. Repeating a completed accept or
dismiss is harmless. Each start, suggestion, failure, acceptance and dismissal also
appears in Activity with its durable run ID. A future worker can call the same service
with a different trigger and retrieve its history through these endpoints.

## Collection health and recovery

Open **Library → Collection health** to filter the latest report and jump to an album in
Owned. The worker checks files under `MCM_MUSIC_DIR` when it refreshes the Beets catalogue.
It flags gaps in track and disc numbering, conflicting or absent tags, missing indexed
files, repeated MusicBrainz recording IDs and missing cover, folder or front image files.
These are review suggestions. Embedded artwork is outside the check, editions can share
recordings, and missing final tracks need a tagged total to be detectable. The report
doesn't modify media. Its timestamp shows when the worker checked the library.

A music import keeps a temporary snapshot of Beets album IDs across interruptions. If
a retry finds a unique match from the interrupted attempt and adds nothing, MCM restores
ownership and leaves the original source alone. Check Activity for ambiguous matches and
source cleanup failures.

The weekday radio worker also checks for missed jobs on startup from 07:00 until 10:00
London time. A late load preserves a nonempty MPD queue. Playback can catch up between
09:00 and 10:00 only if the queue exactly matches today's plan. Activity records the outcome.

## Album lists

**Album lists** holds other people's picks, such as year-end lists. Paste one `Artist - Title`
per line, numbered or not (`Artist: Title` also works if no line uses a dash). A list with a
line MCM cannot read is refused with that line named, so no album goes missing quietly.

After saving, the API first reuses anything MCM already knows about an album, then searches
Spotify, then asks MusicBrainz at its one request a second. A MusicBrainz outage holds up only
that last step. The worker's reconcile finishes whatever is left, and **Try again** does so
straight away. A Spotify match needs the same artist and title. Anything close is offered as a
suggestion, never accepted.

Two entries are the same album if they share a Spotify album, a release group, or an artist
and title. It then appears once, naming every list it is on. Verdicts live on the ordinary
`album` row, created only when there is one, so they are shared by every list and by the
other worklists, and undecided albums appear nowhere else. Nothing here writes to Spotify.

- `GET /album-lists` returns the lists and their distinct albums.
- `POST /album-lists` with `title`, optional `source_url`, and `albums`: either the pasted text or
  `[{"artist": "KMRU", "title": "Kin"}]`. Agents should send pairs, which are never parsed.
- `POST /album-lists/match` retries albums missing a match.
- `POST /album-lists/albums/{item_id}/want`, `/dismiss` or `/undo`.
- `PUT /album-lists/albums/{item_id}` with `artist` and `title` corrects a name.
- `DELETE /album-lists/{id}` removes a list and keeps its verdicts.

## Collection gaps

**Artists** ranks local artists by Spotify track plays recorded by MCM, then album count.
Select a tagged artist, search MusicBrainz by name, or paste a MusicBrainz artist URL or
UUID. Artist lookups are on demand. The API caches each page for an hour. Load further
pages for a complete count. Studio albums and EPs are selected initially. Live releases,
compilations, singles and other releases are optional.

Ownership and worklist states match by MusicBrainz release group. Untagged albums can
appear missing. Adding a release to Acquire reuses its tracked row when possible.
Review the edition before purchasing.

**Upgrades** uses the worker's cached Beets metadata and collection health findings.
It flags recognised lossy formats, lossy tracks below 192 kbps, mixed formats, sample
rates or bit depths, missing files and incomplete albums. Sample rates use Beets'
rounded display values. These are suggestions based on tags, with no audio analysis.
Requested and dismissed decisions survive cache refreshes separately from ownership.
The Requested list is also linked from Acquire. Requests are manual and never replace files.
