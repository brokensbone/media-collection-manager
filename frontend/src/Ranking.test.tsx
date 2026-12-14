import {
	cleanup,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Ranking } from "./Ranking";

afterEach(() => {
	cleanup();
	vi.unstubAllGlobals();
});
it("keeps the unranked pool alphabetical and saves only the user's chosen order at the top", async () => {
	const albums = [
		{ id: "a", artist: "Top", title: "First" },
		{ id: "b", artist: "Zulu", title: "Zed" },
		{ id: "c", artist: "Alpha", title: "Aye" },
	];
	const fetchMock = vi.fn((_url: string, opts?: RequestInit) =>
		Promise.resolve({
			ok: true,
			json: () =>
				Promise.resolve(
					opts?.method
						? { saved: true }
						: { year: 2026, list_length: 1, albums },
				),
		}),
	);
	vi.stubGlobal("fetch", fetchMock);
	render(<Ranking />);
	await screen.findByRole("button", { name: "Drag First" });
	const pool = screen.getByRole("list", { name: "Other albums" });
	expect(
		within(pool)
			.getAllByRole("listitem")
			.map((x) => x.textContent),
	).toEqual([
		expect.stringContaining("Alpha"),
		expect.stringContaining("Zulu"),
	]);
	fireEvent.click(screen.getByRole("button", { name: "Add Zed to ranking" }));
	expect(
		within(screen.getByRole("list", { name: "Ranked albums" })).getByRole(
			"button",
			{ name: "Drag Zed" },
		),
	).toBeTruthy();
	fireEvent.click(screen.getByRole("button", { name: "Freeze ranking" }));
	await waitFor(() =>
		expect(fetchMock).toHaveBeenCalledWith(
			expect.stringMatching(/rankings/),
			expect.objectContaining({
				method: "PUT",
				body: JSON.stringify({ album_ids: ["b", "c", "a"], list_length: 1 }),
			}),
		),
	);
});
