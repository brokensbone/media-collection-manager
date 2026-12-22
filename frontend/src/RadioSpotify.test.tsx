import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RadioSpotify } from "./RadioSpotify";

afterEach(() => {
	cleanup();
	vi.unstubAllGlobals();
});

function stub(sync: object) {
	const fetchMock = vi.fn(() =>
		Promise.resolve({
			ok: true,
			json: () =>
				Promise.resolve({
					enabled: true,
					playlist_url: null,
					error: null,
					track_count: 0,
					skipped: [],
					...sync,
				}),
		}),
	);
	vi.stubGlobal("fetch", fetchMock);
	return fetchMock;
}

describe("RadioSpotify", () => {
	it("links the playlist and lists what was left out", async () => {
		stub({
			status: "synced",
			playlist_url: "https://open.spotify.com/playlist/p1",
			track_count: 37,
			skipped: [
				{ position: 6, artist: "Band", title: "Song", reason: "Not found" },
			],
		});
		render(<RadioSpotify date="2026-12-22" />);
		const link = await screen.findByRole("link", { name: "Spotify playlist" });
		expect(link.getAttribute("href")).toBe(
			"https://open.spotify.com/playlist/p1",
		);
		expect(screen.getByText(/37 tracks synced/)).toBeTruthy();
		expect(screen.getByText("1 left out")).toBeTruthy();
		expect(screen.getByText(/Band — Song: Not found/)).toBeTruthy();
	});

	it("offers to reconnect when permission is missing", async () => {
		stub({
			status: "error",
			error: "Reconnect Spotify to let MCM edit private playlists",
		});
		render(<RadioSpotify date="2026-12-22" />);
		const link = await screen.findByRole("link", { name: "Reconnect" });
		expect(link.getAttribute("href")).toBe("/auth/spotify/login");
	});

	it("says when the copy is behind or not made yet", async () => {
		stub({
			status: "dirty",
			playlist_url: "https://open.spotify.com/playlist/p1",
		});
		render(<RadioSpotify date="2026-12-22" />);
		expect(await screen.findByText(/Changed since the last sync/)).toBeTruthy();
		cleanup();
		stub({ status: "dirty" });
		render(<RadioSpotify date="2026-12-22" />);
		expect(await screen.findByText(/Not synced yet/)).toBeTruthy();
	});

	it("shows nothing when Spotify was not chosen", async () => {
		const fetchMock = stub({ enabled: false, status: "disabled" });
		const { container } = render(<RadioSpotify date="2026-12-22" />);
		await waitFor(() => expect(fetchMock).toHaveBeenCalled());
		expect(container.innerHTML).toBe("");
	});
});
