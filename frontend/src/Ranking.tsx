import { useEffect, useState } from "react";
import { fetchJson } from "./api";
import { useHashParam } from "./hashState";

type Album = { id: string; artist: string; title: string };
type Ranking = { year: number; list_length: number; albums: Album[] };

export function Ranking() {
	const [param, setParam] = useHashParam("year");
	const year = Number(param) || new Date().getFullYear();
	const [yearDraft, setYearDraft] = useState(String(year));
	const [albums, setAlbums] = useState<Album[]>([]);
	const [length, setLength] = useState(20);
	const [status, setStatus] = useState("");
	const [dragged, setDragged] = useState<string | null>(null);
	useEffect(() => {
		setYearDraft(String(year));
		let active = true;
		setAlbums([]);
		setStatus("Loading…");
		fetchJson<Ranking>(`/rankings/${year}`)
			.then((data) => {
				if (active) {
					setAlbums(data.albums);
					setLength(data.list_length);
					setStatus("");
				}
			})
			.catch(() => {
				if (active) setStatus("Could not load ranking.");
			});
		return () => {
			active = false;
		};
	}, [year]);
	function move(from: number, to: number) {
		if (
			from < 0 ||
			to < 0 ||
			from >= albums.length ||
			to >= albums.length ||
			from === to
		)
			return;
		const next = [...albums];
		const [item] = next.splice(from, 1);
		next.splice(to, 0, item);
		setAlbums(next);
		setStatus("Unsaved changes");
	}
	async function save() {
		try {
			await fetchJson(`/rankings/${year}`, {
				method: "PUT",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					album_ids: albums.map((a) => a.id),
					list_length: length,
				}),
			});
			setStatus("Ranking saved");
		} catch {
			setStatus("Could not save ranking. Try again.");
		}
	}
	return (
		<section>
			<h1>Best of the year</h1>
			<p>
				Drag albums into order, or use the arrow buttons. Freeze saves your
				current ranking.
			</p>
			<form
				onSubmit={(e) => {
					e.preventDefault();
					const n = Number(yearDraft);
					if (n >= 1900 && n <= 2100) setParam(String(n));
				}}
			>
				<label>
					Year{" "}
					<input
						type="number"
						min="1900"
						max="2100"
						value={yearDraft}
						onChange={(e) => setYearDraft(e.target.value)}
					/>
				</label>{" "}
				<button type="submit">Choose year</button>
			</form>{" "}
			<label>
				Top{" "}
				<input
					type="number"
					min="1"
					max="10000"
					value={length}
					onChange={(e) => {
						setLength(Math.max(1, Number(e.target.value)));
						setStatus("Unsaved changes");
					}}
				/>
			</label>{" "}
			<button
				type="button"
				onClick={save}
				disabled={
					albums.length === 0 ||
					status === "Loading…" ||
					status === "Could not load ranking."
				}
			>
				Freeze ranking
			</button>
			<p role="status">{status}</p>
			{albums.length === 0 ? (
				<p>No albums found for {year}.</p>
			) : (
				<ol style={{ paddingLeft: "2em" }}>
					{albums.map((album, i) => (
						<li
							key={album.id}
							data-ranking-id={album.id}
							draggable
							onDragStart={() => setDragged(album.id)}
							onDragOver={(e) => e.preventDefault()}
							onDrop={(e) => {
								e.preventDefault();
								move(
									albums.findIndex((a) => a.id === dragged),
									i,
								);
								setDragged(null);
							}}
							style={{
								padding: "0.5em",
								borderBottom: "1px solid #777",
								opacity: i < length ? 1 : 0.65,
							}}
						>
							<button
								type="button"
								aria-label={`Drag ${album.title}`}
								style={{ touchAction: "none", cursor: "grab" }}
								onTouchStart={() => setDragged(album.id)}
								onTouchEnd={(e) => {
									const point = e.changedTouches[0];
									const target = document
										.elementFromPoint(point.clientX, point.clientY)
										?.closest<HTMLElement>("[data-ranking-id]")
										?.dataset.rankingId;
									if (target)
										move(
											albums.findIndex((a) => a.id === album.id),
											albums.findIndex((a) => a.id === target),
										);
									setDragged(null);
								}}
							>
								☰
							</button>{" "}
							<strong>{album.artist}</strong> — {album.title}{" "}
							{i === length && <small> · outside top {length}</small>}{" "}
							<button
								type="button"
								aria-label={`Move ${album.title} up`}
								disabled={i === 0}
								onClick={() => move(i, i - 1)}
							>
								↑
							</button>{" "}
							<button
								type="button"
								aria-label={`Move ${album.title} down`}
								disabled={i === albums.length - 1}
								onClick={() => move(i, i + 1)}
							>
								↓
							</button>
						</li>
					))}
				</ol>
			)}
		</section>
	);
}
