import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Library } from "./Library";

function mockAlbums(body: unknown) {
	vi.stubGlobal(
		"fetch",
		vi.fn(() => Promise.resolve({ json: () => Promise.resolve(body) })),
	);
}

afterEach(() => {
	cleanup();
	vi.unstubAllGlobals();
});

describe("Library", () => {
	it("filters current Spotify saves and unsaves only selected visible albums", async () => {
		const fetcher = vi.fn((url: string) => {
			if (url === "/dismissed/spotify-unsave")
				return Promise.resolve({
					ok: true,
					json: async () => ({ unsaved: [1] }),
				});
			if (url === "/dismissed/spotify-saved")
				return Promise.resolve({ ok: true, json: async () => ["one"] });
			return Promise.resolve({
				ok: true,
				json: async () => [
					{ id: 1, artist: "A", title: "Saved", spotify_id: "one" },
					{ id: 2, artist: "B", title: "Other", spotify_id: "two" },
				],
			});
		});
		vi.stubGlobal("fetch", fetcher);
		vi.spyOn(window, "confirm").mockReturnValue(true);
		render(<Library state="dismissed" />);
		await screen.findByText("Other");
		fireEvent.click(screen.getByRole("button", { name: "Saved on Spotify" }));
		await screen.findByLabelText("Select all visible albums");
		expect(screen.queryByText("Other")).toBeNull();
		fireEvent.click(screen.getByLabelText("Select all visible albums"));
		fireEvent.click(
			screen.getByRole("button", { name: "Unsave 1 from Spotify" }),
		);
		await waitFor(() =>
			expect(fetcher).toHaveBeenCalledWith(
				"/dismissed/spotify-unsave",
				expect.objectContaining({ body: JSON.stringify({ album_ids: [1] }) }),
			),
		);
		vi.restoreAllMocks();
	});
	it("lists albums with ownership", async () => {
		mockAlbums([
			{ id: 1, artist: "A", title: "Owned Album", state: "owned", owned: true },
			{
				id: 2,
				artist: "B",
				title: "Saved Album",
				state: "saved",
				owned: false,
			},
		]);
		const { container } = render(<Library />);
		await screen.findByText("Owned Album");
		expect(container.textContent).toContain("Saved Album");
		expect(container.textContent).toContain("owned");
		expect(container.textContent).toContain("saved");
	});

	it("shows an empty state", async () => {
		mockAlbums([]);
		render(<Library />);
		expect(await screen.findByText(/Nothing here/)).toBeTruthy();
	});

	it("titles the dismissed view and shows its count", async () => {
		mockAlbums([
			{ id: 1, artist: "A", title: "Gone", state: "dismissed", owned: false },
		]);
		render(<Library state="dismissed" />);
		expect(
			await screen.findByRole("heading", { level: 1, name: "Dismissed" }),
		).toBeTruthy();
		expect(screen.getByText("Gone")).toBeTruthy();
		expect(screen.queryByText("dismissed")).toBeNull(); // state column only in mixed lists
	});

	it("shows an error state with Retry when the load fails", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(() => Promise.reject(new Error("down"))),
		);
		render(<Library state="dismissed" />);
		expect(await screen.findByText(/Couldn’t load dismissed/)).toBeTruthy();
		expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
	});
});
