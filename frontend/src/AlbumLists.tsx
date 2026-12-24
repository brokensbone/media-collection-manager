import "./gaps.css";
import "./lists.css";
import { useCallback, useEffect, useState } from "react";
import { fetchJson } from "./api";
import { matchesQuery } from "./filter";
import { setHashParams, useHashParam } from "./hashState";
import { Modal } from "./Modal";
import {
	EmptyState,
	ErrorState,
	FilterBox,
	Loading,
	PageHeader,
	Segmented,
	StatusBadge,
	type Tone,
} from "./ui";

type State = "new" | "saved" | "wanted" | "owned" | "dismissed";
type List = {
	id: number;
	title: string;
	source_url: string | null;
	count: number;
};
type Album = {
	item_id: number;
	artist: string;
	title: string;
	year: number | null;
	art_url: string | null;
	spotify_id: string | null;
	mb_releasegroup_id: string | null;
	state: State;
	tracks_played: number;
	matched: boolean;
	suggestion: { artist: string; title: string } | null;
	lists: { list_id: number; position: number }[];
};
type Data = {
	matching: boolean;
	error: string | null;
	lists: List[];
	albums: Album[];
};
type View = "all" | "unheard" | "played" | "dismissed" | "kept";

const VIEWS: { value: View; label: string }[] = [
	{ value: "all", label: "All" },
	{ value: "unheard", label: "Not listened" },
	{ value: "played", label: "Played" },
	{ value: "dismissed", label: "Not interested" },
	{ value: "kept", label: "Kept" },
];
const STATUS: Record<State, { label: string; tone: Tone }> = {
	new: { label: "Not listened", tone: "muted" },
	saved: { label: "Saved on Spotify", tone: "info" },
	wanted: { label: "In Acquire", tone: "info" },
	owned: { label: "Owned", tone: "ok" },
	dismissed: { label: "Not interested", tone: "muted" },
};

function viewOf(a: Album): View {
	if (a.state === "dismissed") return "dismissed";
	if (a.state !== "new") return "kept";
	return a.tracks_played ? "played" : "unheard";
}

// Actions answer with no body, or with a reason worth showing.
async function send(method: string, path: string, body?: object) {
	const res = await fetch(`/album-lists${path}`, {
		method,
		...(body && {
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify(body),
		}),
	});
	if (res.ok) return;
	const detail = (await res.json().catch(() => null))?.detail;
	throw new Error(
		typeof detail === "string" ? detail : "That didn’t work. Try again.",
	);
}

export function AlbumLists({
	onChange,
	query = "",
}: {
	onChange: () => void;
	query?: string;
}) {
	const [data, setData] = useState<Data | null>(null);
	const [failed, setFailed] = useState(false);
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState("");
	const [adding, setAdding] = useState(false);
	const [renaming, setRenaming] = useState<Album | null>(null);
	const [listParam, setList] = useHashParam("list");
	const [show, setShow] = useHashParam("show");

	const load = useCallback(
		() =>
			fetchJson<Data>("/album-lists").then(
				(next) => {
					setData(next);
					setFailed(false);
				},
				() => setFailed(true),
			),
		[],
	);
	useEffect(() => {
		load();
	}, [load]);
	const unmatched = data?.albums.filter((a) => !a.matched).length ?? 0;
	const matching = data?.matching ?? false;
	// Matching starts just after the response that asked for it, so also watch for it to begin.
	const waiting = matching || (unmatched > 0 && !data?.error);
	useEffect(() => {
		if (!waiting) return;
		const timer = setInterval(load, 3000);
		return () => clearInterval(timer);
	}, [waiting, load]);

	async function act(method: string, path: string, body?: object) {
		setBusy(true);
		setError("");
		try {
			await send(method, path, body);
			await load();
			onChange();
			return true;
		} catch (e) {
			setError((e as Error).message);
			return false;
		} finally {
			setBusy(false);
		}
	}

	if (!data)
		return (
			<>
				<PageHeader title="Album lists" />
				{failed ? (
					<ErrorState what="album lists" onRetry={load} />
				) : (
					<Loading rows={5} />
				)}
			</>
		);

	const list = data.lists.find((l) => String(l.id) === listParam);
	const names = new Map(data.lists.map((l) => [l.id, l.title]));
	const position = (a: Album) =>
		a.lists.find((e) => e.list_id === list?.id)?.position ?? 0;
	const view = VIEWS.find((v) => v.value === show)?.value ?? "all";
	const albums = data.albums
		.filter((a) => !list || a.lists.some((e) => e.list_id === list.id))
		.filter((a) => matchesQuery(`${a.artist} ${a.title}`, query))
		.sort((a, b) =>
			list
				? position(a) - position(b)
				: b.lists.length - a.lists.length || a.artist.localeCompare(b.artist),
		);
	const shown = albums.filter((a) => view === "all" || viewOf(a) === view);

	function row(a: Album) {
		const status = STATUS[a.state];
		const others = a.lists.filter((e) => e.list_id !== list?.id);
		const path = `/albums/${a.item_id}`;
		const near = a.suggestion;
		return (
			<li key={a.item_id}>
				<div className="list-album">
					{a.art_url ? (
						<img className="list-cover" src={a.art_url} alt="" loading="lazy" />
					) : (
						<span className="list-cover" />
					)}
					<div>
						<strong>{a.artist}</strong> — {a.title}
						<StatusBadge tone={status.tone}>
							{a.state === "new" && a.tracks_played
								? `${a.tracks_played} ${a.tracks_played === 1 ? "track" : "tracks"} played`
								: status.label}
						</StatusBadge>
						<p>
							{a.year && `${a.year} · `}
							{a.spotify_id ? (
								<a
									href={`https://open.spotify.com/album/${a.spotify_id}`}
									target="_blank"
									rel="noreferrer"
								>
									Spotify ↗
								</a>
							) : a.matched ? (
								"Not found on Spotify"
							) : (
								"Not matched yet"
							)}
							{a.mb_releasegroup_id ? (
								<>
									{" · "}
									<a
										href={`https://musicbrainz.org/release-group/${a.mb_releasegroup_id}`}
										target="_blank"
										rel="noreferrer"
									>
										MusicBrainz ↗
									</a>
								</>
							) : (
								a.matched && " · Not found on MusicBrainz"
							)}
							{a.matched && !a.spotify_id && (
								<>
									{" · "}
									<button
										type="button"
										className="linklike"
										onClick={() => setRenaming(a)}
									>
										Fix name
									</button>
								</>
							)}
						</p>
						{near && (
							<p>
								Did you mean {near.artist} — {near.title}?{" "}
								<button
									type="button"
									className="linklike"
									disabled={busy}
									onClick={() => act("PUT", path, near)}
								>
									Use this
								</button>
							</p>
						)}
						{others.length > 0 && (list || a.lists.length > 1) && (
							<p>
								{list ? "Also on " : `On ${a.lists.length} lists: `}
								{others.map((e) => names.get(e.list_id)).join(", ")}
							</p>
						)}
					</div>
				</div>
				<div className="gap-tools">
					{(a.state === "wanted" || a.state === "dismissed") && (
						<button
							type="button"
							className="btn-quiet"
							disabled={busy}
							aria-label={`Undo ${a.title}`}
							onClick={() => act("POST", `${path}/undo`)}
						>
							Undo
						</button>
					)}
					{a.state !== "owned" && a.state !== "dismissed" && (
						<button
							type="button"
							disabled={busy}
							aria-label={`Not interested in ${a.title}`}
							onClick={() => act("POST", `${path}/dismiss`)}
						>
							Not interested
						</button>
					)}
					{a.state !== "owned" && a.state !== "wanted" && (
						<button
							type="button"
							disabled={busy}
							aria-label={`Add to Acquire: ${a.title}`}
							onClick={() => act("POST", `${path}/want`)}
						>
							Add to Acquire
						</button>
					)}
				</div>
			</li>
		);
	}

	return (
		<div className="gaps lists">
			<PageHeader
				title="Album lists"
				count={albums.length}
				filter={<FilterBox />}
			>
				{data.lists.length > 0 && (
					<select
						aria-label="List"
						value={list?.id ?? ""}
						onChange={(e) => setList(e.target.value || null)}
					>
						<option value="">All lists</option>
						{data.lists.map((l) => (
							<option key={l.id} value={l.id}>
								{l.title} ({l.count})
							</option>
						))}
					</select>
				)}
				<button type="button" onClick={() => setAdding(true)}>
					Add list
				</button>
			</PageHeader>
			{data.lists.length > 0 && (
				<div className="gap-tools">
					<Segmented
						ariaLabel="Show"
						value={view}
						onChange={(v) => setShow(v === "all" ? null : v)}
						options={VIEWS.map((v) => ({
							...v,
							count:
								v.value === "all"
									? albums.length
									: albums.filter((a) => viewOf(a) === v.value).length,
						}))}
					/>
					{list?.source_url && (
						<a href={list.source_url} target="_blank" rel="noreferrer">
							Source ↗
						</a>
					)}
					{list && (
						<button
							type="button"
							className="btn-quiet"
							disabled={busy}
							onClick={async () => {
								if (
									window.confirm(
										`Delete ${list.title}? Your choices on its albums are kept.`,
									) &&
									(await act("DELETE", `/${list.id}`))
								)
									setList(null);
							}}
						>
							Delete list
						</button>
					)}
				</div>
			)}
			{matching ? (
				<p role="status">
					Matching to Spotify and MusicBrainz. {unmatched} to go.
				</p>
			) : (
				(unmatched > 0 || data.error) && (
					<p role="status">
						{data.error} {unmatched} not matched yet.{" "}
						<button
							type="button"
							className="linklike"
							disabled={busy}
							onClick={() => act("POST", "/match")}
						>
							Try again
						</button>
					</p>
				)
			)}
			{failed && <p role="alert">Couldn’t refresh. Showing the last copy.</p>}
			{error && !adding && !renaming && <p role="alert">{error}</p>}
			{data.lists.length === 0 ? (
				<EmptyState
					title="No lists yet."
					hint="Paste a year-end list to see what you own and what to hear next."
				/>
			) : shown.length === 0 ? (
				<EmptyState title="No albums in this view." />
			) : (
				<ul>{shown.map(row)}</ul>
			)}
			{adding && (
				<AddList
					busy={busy}
					error={error}
					onClose={() => {
						setAdding(false);
						setError("");
					}}
					onAdd={async (body) => {
						if (!(await act("POST", "", body))) return;
						setAdding(false);
						setHashParams({ list: null, show: null, q: null });
					}}
				/>
			)}
			{renaming && (
				<FixName
					album={renaming}
					busy={busy}
					error={error}
					onClose={() => {
						setRenaming(null);
						setError("");
					}}
					onSave={async (body) => {
						if (await act("PUT", `/albums/${renaming.item_id}`, body))
							setRenaming(null);
					}}
				/>
			)}
		</div>
	);
}

type FormProps = { busy: boolean; error: string; onClose: () => void };

function AddList({
	busy,
	error,
	onClose,
	onAdd,
}: FormProps & { onAdd: (body: object) => void }) {
	const [title, setTitle] = useState("");
	const [source, setSource] = useState("");
	const [albums, setAlbums] = useState("");
	return (
		<Modal title="Add list" onClose={onClose}>
			<form
				className="list-form"
				onSubmit={(e) => {
					e.preventDefault();
					onAdd({ title, source_url: source, albums });
				}}
			>
				<label>
					Name
					<input
						type="text"
						required
						maxLength={300}
						data-autofocus
						placeholder="The Bug: Albums of 2026"
						value={title}
						onChange={(e) => setTitle(e.target.value)}
					/>
				</label>
				<label>
					Link (optional)
					<input
						type="text"
						inputMode="url"
						placeholder="https://"
						value={source}
						onChange={(e) => setSource(e.target.value)}
					/>
				</label>
				<label>
					Albums, one per line
					<textarea
						required
						placeholder={"1. Artist - Title\n2. Artist - Title"}
						value={albums}
						onChange={(e) => setAlbums(e.target.value)}
					/>
				</label>
				{error && <p role="alert">{error}</p>}
				<button type="submit" className="btn-primary" disabled={busy}>
					Add list
				</button>
			</form>
		</Modal>
	);
}

function FixName({
	album,
	busy,
	error,
	onClose,
	onSave,
}: FormProps & { album: Album; onSave: (body: object) => void }) {
	const [artist, setArtist] = useState(album.artist);
	const [title, setTitle] = useState(album.title);
	return (
		<Modal title="Fix name" onClose={onClose}>
			<form
				className="list-form"
				onSubmit={(e) => {
					e.preventDefault();
					onSave({ artist, title });
				}}
			>
				<label>
					Artist
					<input
						type="text"
						required
						data-autofocus
						value={artist}
						onChange={(e) => setArtist(e.target.value)}
					/>
				</label>
				<label>
					Title
					<input
						type="text"
						required
						value={title}
						onChange={(e) => setTitle(e.target.value)}
					/>
				</label>
				{error && <p role="alert">{error}</p>}
				<button type="submit" className="btn-primary" disabled={busy}>
					Save and match again
				</button>
			</form>
		</Modal>
	);
}
