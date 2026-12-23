import { useEffect, useState } from "react";
import { fetchJson } from "./api";

type SkippedTrack = {
	position: number;
	artist: string | null;
	title: string | null;
	reason: string | null;
};

type SpotifySync = {
	enabled: boolean;
	status: "disabled" | "dirty" | "synced" | "error";
	playlist_url: string | null;
	error: string | null;
	track_count: number;
	skipped: SkippedTrack[];
};

/** The programme's Spotify copy. Shows nothing unless one has been asked for. */
export function RadioSpotify({ date }: { date: string }) {
	const [sync, setSync] = useState<SpotifySync | null>(null);

	useEffect(() => {
		let current = true;
		setSync(null);
		fetchJson<SpotifySync>(`/radio/schedules/${date}/spotify`)
			.then((result) => current && setSync(result))
			.catch(() => {});
		return () => {
			current = false;
		};
	}, [date]);

	if (!sync?.enabled) return null;
	const reconnect = sync.error?.startsWith("Reconnect Spotify");
	return (
		<div className="radio-note">
			{sync.playlist_url ? (
				<a href={sync.playlist_url}>Spotify playlist</a>
			) : (
				"Spotify playlist"
			)}
			{" · "}
			{sync.status === "synced"
				? `${sync.track_count} tracks synced`
				: sync.status === "error"
					? `Not synced. ${sync.error}.`
					: sync.playlist_url
						? "Changed since the last sync"
						: "Not synced yet"}
			{reconnect ? (
				<>
					{" "}
					<a href="/auth/spotify/login">Reconnect</a>
				</>
			) : null}
			{sync.status === "synced" && sync.skipped.length > 0 ? (
				<details>
					<summary>{sync.skipped.length} left out</summary>
					<ul>
						{sync.skipped.map((track) => (
							<li key={track.position}>
								{track.artist ?? "Unknown artist"} —{" "}
								{track.title ?? "Unknown track"}: {track.reason}
							</li>
						))}
					</ul>
				</details>
			) : null}
		</div>
	);
}
