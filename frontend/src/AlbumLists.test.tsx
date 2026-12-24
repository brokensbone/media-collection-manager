import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AlbumLists } from "./AlbumLists";

afterEach(() => {
	cleanup();
	window.location.hash = "";
	vi.unstubAllGlobals();
});

const album = {
	item_id: 1,
	artist: "KMRU",
	title: "Kin",
	year: 2026,
	art_url: null,
	spotify_id: "kin",
	mb_releasegroup_id: "rg",
	state: "new",
	tracks_played: 0,
	matched: true,
	suggestion: null,
	lists: [
		{ list_id: 1, position: 2 },
		{ list_id: 2, position: 1 },
	],
};
const data = {
	matching: false,
	error: null,
	lists: [
		{ id: 2, title: "Pitchfork", source_url: null, count: 1 },
		{ id: 1, title: "The Bug", source_url: "https://boomkat.test", count: 3 },
	],
	albums: [
		{
			...album,
			item_id: 2,
			artist: "AX",
			title: "Vulcanalia",
			tracks_played: 3,
			lists: [{ list_id: 1, position: 1 }],
		},
		album,
		{
			...album,
			item_id: 3,
			artist: "Godflesh",
			title: "Decay",
			state: "dismissed",
			lists: [{ list_id: 1, position: 3 }],
		},
	],
};
const ok = (value: unknown) => ({ ok: true, json: async () => value });
const titles = () =>
	screen
		.getAllByRole("listitem")
		.map((li) => li.querySelector("strong")?.textContent);

it("puts albums on several lists first, and names the other lists", async () => {
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => ok(data)),
	);
	window.location.hash = "#lists";
	render(<AlbumLists onChange={vi.fn()} />);
	await screen.findByText("On 2 lists: The Bug, Pitchfork");
	expect(titles()).toEqual(["KMRU", "AX", "Godflesh"]);
	const [spotify] = screen.getAllByRole("link", { name: "Open on Spotify" });
	expect(spotify.getAttribute("href")).toBe(
		"https://open.spotify.com/album/kin",
	);
	fireEvent.change(screen.getByLabelText("List"), { target: { value: "1" } });
	await screen.findByText("Also on Pitchfork");
	expect(titles()).toEqual(["AX", "KMRU", "Godflesh"]);
});

it("separates not listened, played and not interested", async () => {
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => ok(data)),
	);
	render(<AlbumLists onChange={vi.fn()} />);
	const views = {
		"Not listened": "KMRU",
		Played: "AX",
		"Not interested": "Godflesh",
	};
	for (const [label, artist] of Object.entries(views)) {
		fireEvent.click(await screen.findByRole("button", { name: `${label} 1` }));
		expect(titles()).toEqual([artist]);
	}
	expect(screen.getByRole("button", { name: "Undo Decay" })).toBeTruthy();
});

it("saves a verdict and refreshes the counts", async () => {
	const fetch = vi.fn(async (_url: string, _init?: RequestInit) => ok(data));
	vi.stubGlobal("fetch", fetch);
	const change = vi.fn();
	render(<AlbumLists onChange={change} />);
	fireEvent.click(
		await screen.findByRole("button", { name: "Not interested in Kin" }),
	);
	await waitFor(() => expect(change).toHaveBeenCalledOnce());
	expect(fetch).toHaveBeenCalledWith("/album-lists/albums/1/dismiss", {
		method: "POST",
	});
});

it("keeps the pasted list and says which line it could not read", async () => {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (_url: string, init?: RequestInit) =>
			init
				? {
						ok: false,
						json: async () => ({ detail: "Could not read: nonsense" }),
					}
				: ok({ ...data, lists: [], albums: [] }),
		),
	);
	render(<AlbumLists onChange={vi.fn()} />);
	await screen.findByText("No lists yet.");
	fireEvent.click(screen.getByRole("button", { name: "Add list" }));
	fireEvent.change(screen.getByLabelText("Name"), { target: { value: "L" } });
	const box = screen.getByLabelText<HTMLTextAreaElement>(
		"Albums, one per line",
	);
	fireEvent.change(box, { target: { value: "nonsense" } });
	fireEvent.submit(box);
	await screen.findByText("Could not read: nonsense");
	expect(box.value).toBe("nonsense");
});
