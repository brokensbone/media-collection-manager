import "./ranking.css";
import { useEffect, useRef, useState } from "react";
import { fetchJson } from "./api";
import { matchesQuery } from "./filter";
import { useHashParam } from "./hashState";
import { ErrorState, Loading, PageHeader } from "./ui";

type Album = { id: string; artist: string; title: string };
type Selection = { selected_ids: string[]; list_length: number };
type YearData = Selection & { albums: Album[] };
const alphabetical = (a: Album, b: Album) =>
	a.artist.localeCompare(b.artist) ||
	a.title.localeCompare(b.title) ||
	a.id.localeCompare(b.id);

export function Ranking() {
	const [param, setYear] = useHashParam("year");
	const n = Number(param);
	const year =
		Number.isInteger(n) && n >= 1900 && n <= 2100
			? n
			: new Date().getFullYear();
	return <YearList key={year} year={year} choose={setYear} />;
}

function YearList({
	year,
	choose,
}: {
	year: number;
	choose: (year: string) => void;
}) {
	const [draft, setDraft] = useState(String(year));
	const [data, setData] = useState<YearData | null>(null);
	const [failed, setFailed] = useState(false);
	const [attempt, retry] = useState(0);
	const [size, setSize] = useState("");
	const [query, setQuery] = useState("");
	const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">(
		"idle",
	);
	const queue = useRef(Promise.resolve());
	const url = `/rankings/${year}`;
	// biome-ignore lint/correctness/useExhaustiveDependencies: attempt retries a failed load
	useEffect(() => {
		let live = true;
		setFailed(false);
		fetchJson<YearData>(url)
			.then((result) => {
				if (!live) return;
				setData({ ...result, albums: [...result.albums].sort(alphabetical) });
				setSize(String(result.list_length));
			})
			.catch(() => {
				if (live) setFailed(true);
			});
		return () => {
			live = false;
		};
	}, [url, attempt]);

	// Save complete snapshots in click order. Only the latest request controls the indicator.
	function save(next: Selection) {
		setStatus("saving");
		setData((current) => current && { ...current, ...next });
		const pending = queue.current.then(async () => {
			try {
				await fetchJson(url, {
					method: "PUT",
					headers: { "Content-Type": "application/json" },
					body: JSON.stringify({
						album_ids: next.selected_ids,
						list_length: next.list_length,
					}),
				});
				if (queue.current === pending) setStatus("saved");
			} catch {
				if (queue.current === pending) setStatus("error");
			}
		});
		queue.current = pending;
	}

	const ids = data?.selected_ids ?? [];
	const selected = new Set(ids);
	const albums = data?.albums ?? [];
	const byId = new Map(albums.map((a) => [a.id, a]));
	const inside = ids
		.map(
			(id) =>
				byId.get(id) ?? { id, artist: "Unavailable", title: `Album #${id}` },
		)
		.sort(alphabetical);
	const outside = albums.filter((a) => !selected.has(a.id));
	const shown = outside.filter((a) =>
		matchesQuery(`${a.artist} ${a.title}`, query),
	);
	const limit = data?.list_length ?? 20;
	const spaces = limit - ids.length;
	const validSize =
		Number.isInteger(Number(size)) &&
		Number(size) >= 1 &&
		Number(size) <= 10000;
	const tooSmall = validSize && Number(size) < ids.length;
	function applySize() {
		if (!validSize || tooSmall) {
			setSize(String(limit));
			return;
		}
		if (Number(size) !== limit)
			save({ selected_ids: ids, list_length: Number(size) });
	}
	function row(a: Album) {
		const included = selected.has(a.id);
		const action = included ? "Remove" : "Add";
		return (
			<li key={a.id}>
				<div>
					<strong>{a.artist}</strong>
					<span>{a.title}</span>
				</div>
				<button
					type="button"
					className={included ? "btn-quiet" : ""}
					disabled={!included && spaces === 0}
					aria-label={`${action} ${a.title}`}
					onClick={() =>
						save({
							selected_ids: included
								? ids.filter((id) => id !== a.id)
								: [...ids, a.id],
							list_length: limit,
						})
					}
				>
					{action}
				</button>
			</li>
		);
	}
	return (
		<section className="best-year">
			<PageHeader title={`Best of ${year}`}>
				<form
					onSubmit={(e) => {
						e.preventDefault();
						choose(draft);
					}}
				>
					<label>
						Year{" "}
						<input
							type="number"
							min="1900"
							max="2100"
							required
							value={draft}
							onChange={(e) => setDraft(e.target.value)}
						/>
					</label>
					<button
						type="submit"
						disabled={
							status === "saving" ||
							status === "error" ||
							Number(draft) === year
						}
					>
						Go
					</button>
				</form>
			</PageHeader>
			{failed ? (
				<ErrorState what="year list" onRetry={() => retry((n) => n + 1)} />
			) : !data ? (
				<Loading rows={5} />
			) : (
				<>
					<div className="best-settings">
						<label>
							List size{" "}
							<input
								type="number"
								min={Math.max(1, ids.length)}
								max="10000"
								value={size}
								onChange={(e) => setSize(e.target.value)}
								onBlur={applySize}
								onKeyDown={(e) => {
									if (e.key === "Enter") e.currentTarget.blur();
								}}
							/>
						</label>
						<span role="status">
							{status === "error"
								? "Could not save."
								: status === "saving"
									? "Saving…"
									: status === "saved"
										? "Saved"
										: "Changes save automatically"}
						</span>
						{status === "error" && (
							<button
								type="button"
								onClick={() => save({ selected_ids: ids, list_length: limit })}
							>
								Retry save
							</button>
						)}
					</div>
					{tooSmall && (
						<p role="alert">
							Remove {ids.length - Number(size)} first to reduce the list to{" "}
							{size}.
						</p>
					)}
					{!validSize && (
						<p role="alert">Choose a whole number from 1 to 10,000.</p>
					)}
					<div className="best-columns">
						<section>
							<header>
								<h2>In</h2>
								<span>
									{ids.length} / {limit}
								</span>
							</header>
							<p className="best-hint">
								{spaces === 0
									? "List full. Remove a pick or increase the size."
									: `${spaces} open ${spaces === 1 ? "spot" : "spots"}. Pick from Out.`}
							</p>
							<ul aria-label="In">{inside.map(row)}</ul>
							{!inside.length && <p className="best-empty">No picks yet.</p>}
						</section>
						<section>
							<header>
								<h2>Out</h2>
								<span>{outside.length}</span>
							</header>
							<input
								type="search"
								className="filter-input"
								aria-label="Search Out"
								placeholder="Find an artist or album"
								value={query}
								onChange={(e) => setQuery(e.target.value)}
							/>
							<ul aria-label="Out">{shown.map(row)}</ul>
							{!shown.length && (
								<p className="best-empty">
									{!albums.length
										? `No albums found for ${year}.`
										: outside.length
											? "No matching albums."
											: "All albums are in."}
								</p>
							)}
						</section>
					</div>
				</>
			)}
		</section>
	);
}
