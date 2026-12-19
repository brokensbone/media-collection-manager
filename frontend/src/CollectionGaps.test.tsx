import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CollectionGaps } from "./CollectionGaps";

afterEach(() => {
	cleanup();
	window.location.hash = "";
	vi.unstubAllGlobals();
});
const response = (value: unknown) => ({ json: async () => value });
it("opens tagged artists directly, in listening order", async () => {
	window.location.hash = "#gaps";
	vi.stubGlobal(
		"fetch",
		vi.fn(async () =>
			response([{ id: "artist-id", name: "A", plays: 12, albums: 3 }]),
		),
	);
	render(<CollectionGaps onChange={vi.fn()} />);
	expect((await screen.findByText("A")).getAttribute("href")).toBe(
		"#gaps?artist=A&id=artist-id",
	);
});
it("defaults to albums and EPs, filters live releases and adds a paged gap", async () => {
	window.location.hash = "#gaps?artist=A&id=artist-id";
	const group = {
		id: "1",
		title: "LP",
		primary: "Album",
		secondary: [],
		year: "2012",
		state: "owned",
	};
	const fetch = vi
		.fn()
		.mockResolvedValueOnce(
			response({
				groups: [
					group,
					{ ...group, id: "2", title: "Live set", secondary: ["Live"] },
				],
				next: 2,
			}),
		)
		.mockResolvedValueOnce(
			response({
				groups: [
					{
						...group,
						id: "3",
						title: "New EP",
						primary: "EP",
						state: "missing",
					},
				],
				next: null,
			}),
		)
		.mockResolvedValueOnce(response({ id: 1 }));
	vi.stubGlobal("fetch", fetch);
	const change = vi.fn();
	render(<CollectionGaps onChange={change} />);
	await screen.findByText("LP");
	expect(screen.queryByText("Live set")).toBeNull();
	fireEvent.click(screen.getByLabelText("Live"));
	expect(screen.getByText("Live set")).toBeTruthy();
	fireEvent.click(screen.getByText("Load more releases"));
	await screen.findByText("New EP");
	fireEvent.click(screen.getByText("Add to Acquire"));
	await screen.findByText("In Acquire");
	expect(fetch).toHaveBeenLastCalledWith(
		"/gaps/artists/artist-id/3/want?offset=2",
		{ method: "POST" },
	);
	expect(change).toHaveBeenCalledOnce();
});
it("moves a request without removing its link to Owned", async () => {
	window.location.hash = "#gaps?tab=upgrades";
	const fetch = vi
		.fn()
		.mockResolvedValueOnce(
			response({
				scanned: true,
				items: [
					{
						id: "7",
						artist: "A",
						title: "LP",
						status: "review",
						details: ["128 kbps"],
						reasons: ["Lossy"],
						url: "https://bandcamp.com",
					},
				],
			}),
		)
		.mockResolvedValueOnce(response({ status: "requested" }));
	vi.stubGlobal("fetch", fetch);
	render(<CollectionGaps onChange={vi.fn()} />);
	fireEvent.click(await screen.findByText("Request upgrade"));
	await screen.findByText("No albums in this view.");
	fireEvent.click(screen.getByRole("button", { name: /Requested/ }));
	expect(screen.getByText("A — LP").getAttribute("href")).toBe("#owned?sel=7");
	expect(fetch).toHaveBeenLastCalledWith("/gaps/upgrades/7/requested", {
		method: "POST",
	});
});
