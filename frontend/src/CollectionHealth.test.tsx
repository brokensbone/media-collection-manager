import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CollectionHealth } from "./CollectionHealth";

afterEach(() => {
	cleanup();
	vi.unstubAllGlobals();
});
it("filters findings and links to the exact owned album", async () => {
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => ({
			json: async () => ({
				checked_at: "2026-01-01T06:00:00Z",
				albums: 4,
				findings: [
					{
						id: "1",
						artist: "Burial",
						title: "Untrue",
						issues: { Files: ["Missing file"] },
					},
					{
						id: "2",
						artist: "Other",
						title: "LP",
						issues: { Tags: ["Missing title"] },
					},
				],
			}),
		})),
	);
	render(<CollectionHealth />);
	expect(
		(await screen.findByText("Burial — Untrue")).getAttribute("href"),
	).toBe("#owned?sel=1");
	fireEvent.click(screen.getByRole("button", { name: /Files/ }));
	expect(screen.queryByText("Other — LP")).toBeNull();
	expect(screen.getByText(/Missing file/)).toBeTruthy();
});
it("distinguishes a missing snapshot from a clean report", async () => {
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => ({
			json: async () => ({ checked_at: null, albums: 0, findings: [] }),
		})),
	);
	render(<CollectionHealth />);
	expect(await screen.findByText(/No health report yet/)).toBeTruthy();
});
