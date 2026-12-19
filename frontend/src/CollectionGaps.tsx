import "./gaps.css";
import { useEffect, useState } from "react";
import { fetchJson } from "./api";
import { matchesQuery } from "./filter";
import { useHashParam } from "./hashState";
import {
	EmptyState,
	ErrorState,
	Loading,
	PageHeader,
	Segmented,
	SegmentedLinks,
} from "./ui";

type Artist = {
	id: string | null;
	name: string;
	plays: number;
	albums: number;
};
type Choice = { id: string; name: string; note: string };
type Release = {
	id: string;
	title: string;
	primary: string;
	secondary: string[];
	year: string;
	state: string;
	offset: number;
};
type Page = { artist?: string; groups: Release[]; next: number | null };
type Upgrade = {
	id: string;
	artist: string;
	title: string;
	status: string;
	details: string[];
	reasons: string[];
	url: string;
};
type Report = { scanned: boolean; items: Upgrade[] };
type Props = { onChange: () => void };

function useData<T>(url: string) {
	const [data, setData] = useState<T | null>(null);
	const [failed, setFailed] = useState(false);
	const [attempt, setAttempt] = useState(0);
	// biome-ignore lint/correctness/useExhaustiveDependencies: manual retry
	useEffect(() => {
		let live = true;
		setFailed(false);
		setData(null);
		fetchJson<T>(url)
			.then((value) => {
				if (live) setData(value);
			})
			.catch(() => {
				if (live) setFailed(true);
			});
		return () => {
			live = false;
		};
	}, [url, attempt]);
	return {
		data,
		setData,
		wait: failed ? (
			<ErrorState
				what="collection data"
				onRetry={() => setAttempt((n) => n + 1)}
			/>
		) : (
			<Loading rows={4} />
		),
	};
}

export function CollectionGaps({ onChange }: Props) {
	const [tab] = useHashParam("tab");
	const [artist] = useHashParam("artist");
	const [id] = useHashParam("id");
	return (
		<div className="gaps">
			<PageHeader title="Collection gaps">
				<SegmentedLinks
					ariaLabel="Worklist"
					current={tab === "upgrades" ? "upgrades" : "artists"}
					items={[
						{ key: "artists", label: "Artists", href: "#gaps" },
						{ key: "upgrades", label: "Upgrades", href: "#gaps?tab=upgrades" },
					]}
				/>
			</PageHeader>
			{tab === "upgrades" ? (
				<Upgrades />
			) : id ? (
				<Discography
					key={id}
					id={id}
					name={artist ?? "Artist"}
					onChange={onChange}
				/>
			) : artist ? (
				<Choices key={artist} name={artist} />
			) : (
				<Artists />
			)}
		</div>
	);
}

function Artists() {
	const { data, wait } = useData<Artist[]>("/gaps/artists");
	const [name, setName] = useState("");
	const rows = data?.filter((a) => matchesQuery(a.name, name));
	const [count, setCount] = useState(50);
	return (
		<>
			<form
				className="gap-tools"
				onSubmit={(e) => {
					e.preventDefault();
					const mbid = name
						.trim()
						.match(
							/^(?:https:\/\/musicbrainz\.org\/artist\/)?([a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})\/?$/i,
						);
					if (mbid) window.location.hash = `gaps?id=${mbid[1]}`;
					else if (name.trim())
						window.location.hash = `gaps?artist=${encodeURIComponent(name.trim())}`;
				}}
			>
				<input
					className="filter-input"
					type="search"
					aria-label="Artist name"
					placeholder="Artist name or MusicBrainz URL"
					value={name}
					onChange={(e) => setName(e.target.value)}
				/>
				<button disabled={!name.trim()} type="submit">
					Search MusicBrainz
				</button>
			</form>
			<p>
				Artists ranked by Spotify track plays recorded in MCM, then by albums
				owned.
			</p>
			{!rows ? (
				wait
			) : (
				<>
					<ul>
						{rows.slice(0, count).map((a) => (
							<li key={a.name}>
								<a
									href={`#gaps?artist=${encodeURIComponent(a.name)}${a.id ? `&id=${a.id}` : ""}`}
								>
									{a.name}
								</a>
								<span>
									{a.plays} plays · {a.albums} owned
								</span>
							</li>
						))}
					</ul>
					{!rows.length && (
						<EmptyState title="No local matches. Search MusicBrainz to find another artist." />
					)}
					{rows.length > count && (
						<button type="button" onClick={() => setCount((n) => n + 50)}>
							Show more artists
						</button>
					)}
				</>
			)}
		</>
	);
}

function Choices({ name }: { name: string }) {
	const { data, wait } = useData<Choice[]>(
		`/gaps/search?q=${encodeURIComponent(name)}`,
	);
	return (
		<>
			<a href="#gaps">← Artists</a>
			<h2>MusicBrainz matches for {name}</h2>
			{!data ? (
				wait
			) : (
				<ul>
					{data.map((a) => (
						<li key={a.id}>
							<a href={`#gaps?artist=${encodeURIComponent(a.name)}&id=${a.id}`}>
								{a.name} {a.note && `· ${a.note}`}
							</a>
							<a
								href={`https://musicbrainz.org/artist/${a.id}`}
								target="_blank"
								rel="noreferrer"
							>
								MusicBrainz ↗
							</a>
						</li>
					))}
				</ul>
			)}
			{data?.length === 0 && (
				<EmptyState title="No artist found. Try another spelling." />
			)}
		</>
	);
}

const kinds = [
	"Studio albums",
	"EPs",
	"Singles",
	"Live",
	"Compilations",
	"Other",
];
function kind(r: Release) {
	if (r.secondary.includes("Live")) return "Live";
	if (r.secondary.includes("Compilation")) return "Compilations";
	if (r.secondary.length) return "Other";
	return (
		(
			{ Album: "Studio albums", EP: "EPs", Single: "Singles" } as Record<
				string,
				string
			>
		)[r.primary] ?? "Other"
	);
}

function Discography({
	id,
	name,
	onChange,
}: Props & { id: string; name: string }) {
	const url = `/gaps/artists/${encodeURIComponent(id)}`;
	const { data, setData, wait } = useData<Page>(url);
	const [types, setTypes] = useState(kinds.slice(0, 2));
	const [missing, setMissing] = useState(false);
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState("");
	if (!data)
		return (
			<>
				<a href="#gaps">← Artists</a>
				{wait}
			</>
		);
	const all = data.groups
		.filter((r) => types.includes(kind(r)))
		.sort(
			(a, b) => a.year.localeCompare(b.year) || a.title.localeCompare(b.title),
		);
	const shown = all.filter((r) => !missing || r.state === "missing");
	async function more(page: Page) {
		setBusy(true);
		setError("");
		try {
			const next = await fetchJson<Page>(`${url}?offset=${page.next}`);
			const ids = new Set(page.groups.map((r) => r.id));
			setData({
				artist: page.artist || next.artist,
				next: next.next,
				groups: [
					...page.groups,
					...next.groups
						.filter((r) => !ids.has(r.id))
						.map((r) => ({ ...r, offset: page.next ?? 0 })),
				],
			});
		} catch {
			setError("Could not load the next releases. Try again.");
		} finally {
			setBusy(false);
		}
	}
	async function want(r: Release) {
		setBusy(true);
		setError("");
		try {
			await fetchJson(`${url}/${r.id}/want?offset=${r.offset ?? 0}`, {
				method: "POST",
			});
			setData(
				(current) =>
					current && {
						...current,
						groups: current.groups.map((g) =>
							g.id === r.id ? { ...g, state: "wanted" } : g,
						),
					},
			);
			onChange();
		} catch {
			setError(
				"Could not add this release. Refresh to check its current status.",
			);
		} finally {
			setBusy(false);
		}
	}
	return (
		<>
			<a href="#gaps">← Artists</a>
			<h2>{data.artist || name}</h2>
			<p>
				{all.filter((r) => r.state === "owned").length} of {all.length} owned ·{" "}
				{all.filter((r) => r.state === "missing").length} missing{" "}
				{data.next !== null && "· Partial discography"}
			</p>
			<div className="gap-tools">
				{kinds.map((k) => (
					<label key={k}>
						<input
							type="checkbox"
							checked={types.includes(k)}
							onChange={() =>
								setTypes(
									types.includes(k)
										? types.filter((t) => t !== k)
										: [...types, k],
								)
							}
						/>{" "}
						{k}
					</label>
				))}
				<label>
					<input
						type="checkbox"
						checked={missing}
						onChange={() => setMissing(!missing)}
					/>{" "}
					Missing only
				</label>
			</div>
			<p>
				Matches use MusicBrainz release groups. Untagged copies may appear
				missing.
			</p>
			{error && <p role="alert">{error}</p>}
			<ul>
				{shown.map((r) => (
					<li key={r.id}>
						<div>
							<a
								href={`https://musicbrainz.org/release-group/${r.id}`}
								target="_blank"
								rel="noreferrer"
							>
								{r.title}
							</a>
							<p>
								{[r.year, r.primary, ...r.secondary]
									.filter(Boolean)
									.join(" · ")}
							</p>
						</div>
						<div className="gap-tools">
							{r.state === "wanted" ? (
								<a href="#acquire">In Acquire</a>
							) : (
								<span>{r.state}</span>
							)}
							{!["owned", "wanted"].includes(r.state) && (
								<button type="button" disabled={busy} onClick={() => want(r)}>
									Add to Acquire
								</button>
							)}
						</div>
					</li>
				))}
			</ul>
			{!shown.length && (
				<EmptyState title="No releases match the selected filters." />
			)}
			{data.next !== null && (
				<button type="button" disabled={busy} onClick={() => more(data)}>
					Load more releases
				</button>
			)}
		</>
	);
}

function Upgrades() {
	const { data, setData, wait } = useData<Report>("/gaps/upgrades");
	const [view, setStatus] = useHashParam("status");
	const status = view === "requested" || view === "dismissed" ? view : "review";
	const [filter, setFilter] = useState("");
	const [limit, setLimit] = useState(50);
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState("");
	if (!data) return wait;
	const rows = data.items.filter((r) =>
		matchesQuery(
			[r.artist, r.title, ...r.details, ...r.reasons].join(" "),
			filter,
		),
	);
	const shown = rows.filter((r) => r.status === status);
	async function decide(id: string, next: string) {
		setBusy(true);
		setError("");
		try {
			await fetchJson(`/gaps/upgrades/${encodeURIComponent(id)}/${next}`, {
				method: "POST",
			});
			setData(
				(current) =>
					current && {
						...current,
						items: current.items
							.filter(
								(r) => r.id !== id || next !== "review" || r.reasons.length > 0,
							)
							.map((r) => (r.id === id ? { ...r, status: next } : r)),
					},
			);
		} catch {
			setError("Could not save the upgrade decision. Try again.");
		} finally {
			setBusy(false);
		}
	}
	return (
		<>
			<p>
				Request a better copy while keeping the current album in Owned. Requests
				stay here until you clear them. No files are replaced.
			</p>
			<div className="gap-tools">
				<Segmented
					ariaLabel="Upgrade status"
					value={status}
					onChange={(v) => {
						setStatus(v);
						setLimit(50);
					}}
					options={["review", "requested", "dismissed"].map((value) => ({
						value,
						label:
							value === "review"
								? "Review"
								: value === "requested"
									? "Requested"
									: "Dismissed",
						count: rows.filter((r) => r.status === value).length,
					}))}
				/>
				<input
					type="search"
					className="filter-input"
					aria-label="Filter upgrades"
					value={filter}
					onChange={(e) => setFilter(e.target.value)}
					placeholder="Artist, album, format or issue"
				/>
			</div>
			{!data.scanned && (
				<p>Audio details are waiting for the next library refresh.</p>
			)}
			{error && <p role="alert">{error}</p>}
			<ul>
				{shown.slice(0, limit).map((r) => (
					<li key={r.id}>
						<div>
							<a href={`#owned?sel=${encodeURIComponent(r.id)}`}>
								{r.artist} — {r.title}
							</a>
							<p>{r.details.join(" · ") || "Audio details unavailable"}</p>
							<strong>
								{r.reasons.join(" · ") || "No current quality flags"}
							</strong>
						</div>
						<div className="gap-tools">
							{status === "requested" ? (
								<a href={r.url} target="_blank" rel="noreferrer">
									Bandcamp ↗
								</a>
							) : (
								<button
									type="button"
									disabled={busy}
									onClick={() => decide(r.id, "requested")}
								>
									Request upgrade
								</button>
							)}
							{status !== "review" && (
								<button
									type="button"
									disabled={busy}
									onClick={() => decide(r.id, "review")}
								>
									Return to review
								</button>
							)}
							{status !== "dismissed" && (
								<button
									type="button"
									disabled={busy}
									onClick={() => decide(r.id, "dismissed")}
								>
									Dismiss
								</button>
							)}
						</div>
					</li>
				))}
			</ul>
			{!shown.length && <EmptyState title="No albums in this view." />}
			{shown.length > limit && (
				<button type="button" onClick={() => setLimit((n) => n + 50)}>
					Show more
				</button>
			)}
		</>
	);
}
