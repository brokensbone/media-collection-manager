import {
	closestCenter,
	DndContext,
	type DragEndEvent,
	KeyboardSensor,
	MouseSensor,
	TouchSensor,
	useSensor,
	useSensors,
} from "@dnd-kit/core";
import {
	arrayMove,
	SortableContext,
	sortableKeyboardCoordinates,
	useSortable,
	verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useEffect, useState } from "react";
import { fetchJson } from "./api";
import { useHashParam } from "./hashState";

type Album = { id: string; artist: string; title: string };
type Ranking = { year: number; list_length: number; albums: Album[] };
const alphabetical = (a: Album, b: Album) =>
	a.artist.localeCompare(b.artist) ||
	a.title.localeCompare(b.title) ||
	a.id.localeCompare(b.id);

function AlbumRow({
	album,
	index,
	ranked,
	onMove,
	onAdd,
}: {
	album: Album;
	index: number;
	ranked: boolean;
	onMove: (delta: number) => void;
	onAdd: () => void;
}) {
	const {
		attributes,
		listeners,
		setNodeRef,
		setActivatorNodeRef,
		transform,
		transition,
		isDragging,
	} = useSortable({ id: album.id });
	return (
		<li
			ref={setNodeRef}
			style={{
				transform: CSS.Transform.toString(transform),
				transition,
				opacity: isDragging ? 0.5 : 1,
				padding: "0.5em",
				borderBottom: "1px solid #777",
				listStyle: ranked ? "decimal" : "none",
			}}
		>
			<button
				ref={setActivatorNodeRef}
				type="button"
				aria-label={`Drag ${album.title}`}
				style={{ touchAction: "none", cursor: "grab" }}
				{...attributes}
				{...listeners}
			>
				☰
			</button>{" "}
			<strong>{album.artist}</strong> — {album.title}{" "}
			{ranked ? (
				<>
					<button
						type="button"
						disabled={index === 0}
						aria-label={`Move ${album.title} up`}
						onClick={() => onMove(-1)}
					>
						↑
					</button>{" "}
					<button
						type="button"
						aria-label={`Move ${album.title} down`}
						onClick={() => onMove(1)}
					>
						↓
					</button>
				</>
			) : (
				<button
					type="button"
					onClick={onAdd}
					aria-label={`Add ${album.title} to ranking`}
				>
					Add to top
				</button>
			)}
		</li>
	);
}

export function Ranking() {
	const [param, setParam] = useHashParam("year");
	const year = Number(param) || new Date().getFullYear();
	const [yearDraft, setYearDraft] = useState(String(year));
	const [albums, setAlbums] = useState<Album[]>([]);
	const [length, setLength] = useState(20);
	const [status, setStatus] = useState("");
	const sensors = useSensors(
		useSensor(MouseSensor, { activationConstraint: { distance: 6 } }),
		useSensor(TouchSensor, {
			activationConstraint: { delay: 180, tolerance: 8 },
		}),
		useSensor(KeyboardSensor, {
			coordinateGetter: sortableKeyboardCoordinates,
		}),
	);
	useEffect(() => {
		let active = true;
		setYearDraft(String(year));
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
	const ranked = albums.slice(0, length);
	const remaining = albums.slice(length).sort(alphabetical);
	const ordered = [...ranked, ...remaining];
	function reorder(from: number, to: number) {
		if (
			from < 0 ||
			to < 0 ||
			from >= ordered.length ||
			to >= ordered.length ||
			from === to
		)
			return;
		setAlbums(arrayMove(ordered, from, to));
		setStatus("Unsaved changes");
	}
	function dragEnd(event: DragEndEvent) {
		if (!event.over) return;
		reorder(
			ordered.findIndex((a) => a.id === event.active.id),
			ordered.findIndex((a) => a.id === event.over?.id),
		);
	}
	async function save() {
		try {
			await fetchJson(`/rankings/${year}`, {
				method: "PUT",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					album_ids: ordered.map((a) => a.id),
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
				Drag albums into your top list, or use the buttons. Freeze saves your
				ranking.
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
			</form>
			<label>
				Top{" "}
				<input
					type="number"
					min="1"
					max="10000"
					value={length}
					onChange={(e) => {
						setAlbums(ordered);
						setLength(Math.max(1, Number(e.target.value)));
						setStatus("Unsaved changes");
					}}
				/>
			</label>{" "}
			<button
				type="button"
				disabled={
					!albums.length ||
					status === "Loading…" ||
					status === "Could not load ranking."
				}
				onClick={save}
			>
				Freeze ranking
			</button>
			<p role="status">{status}</p>
			{!albums.length ? (
				<p>No albums found for {year}.</p>
			) : (
				<DndContext
					sensors={sensors}
					collisionDetection={closestCenter}
					onDragEnd={dragEnd}
				>
					<SortableContext
						items={ordered.map((a) => a.id)}
						strategy={verticalListSortingStrategy}
					>
						<h2>Top {length}</h2>
						<ol aria-label="Ranked albums">
							{ranked.map((a, i) => (
								<AlbumRow
									key={a.id}
									album={a}
									index={i}
									ranked
									onMove={(delta) => reorder(i, i + delta)}
									onAdd={() => {}}
								/>
							))}
						</ol>
						<h2>Other albums</h2>
						<ul aria-label="Other albums" style={{ paddingLeft: 0 }}>
							{remaining.map((a, i) => (
								<AlbumRow
									key={a.id}
									album={a}
									index={i}
									ranked={false}
									onMove={() => {}}
									onAdd={() =>
										reorder(ranked.length + i, Math.max(0, ranked.length - 1))
									}
								/>
							))}
						</ul>
					</SortableContext>
				</DndContext>
			)}
		</section>
	);
}
