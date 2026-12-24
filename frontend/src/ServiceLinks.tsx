import "./pages-library.css";
import { SpotifyIcon } from "./icons";

// An album's Spotify and MusicBrainz pages as icon pills. Goes inside a `.pill-row`.
export function ServiceLinks({
	spotifyId,
	releaseGroupId,
}: {
	spotifyId: string | null;
	releaseGroupId: string | null;
}) {
	return (
		<>
			{spotifyId && (
				<a
					className="pill pill-sp"
					href={`https://open.spotify.com/album/${spotifyId}`}
					target="_blank"
					rel="noopener noreferrer"
					title="Open on Spotify"
					aria-label="Open on Spotify"
				>
					<SpotifyIcon size={13} />
				</a>
			)}
			{releaseGroupId && (
				<a
					className="pill pill-mb"
					href={`https://musicbrainz.org/release-group/${releaseGroupId}`}
					target="_blank"
					rel="noopener noreferrer"
					title="Open on MusicBrainz"
					aria-label="Open on MusicBrainz"
				>
					MB
				</a>
			)}
		</>
	);
}
