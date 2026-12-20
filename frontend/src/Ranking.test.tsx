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
	window.location.hash = "";
});
const albums = [
	{ id: "a", artist: "Top", title: "First" },
	{ id: "b", artist: "Zulu", title: "Zed" },
	{ id: "c", artist: "Alpha", title: "Aye" },
];
function setup(ids: string[] = [], length = 2) {
	window.location.hash = "#ranking?year=2026";
	const mock = vi.fn((_url: string, opts?: RequestInit) =>
		Promise.resolve({
			ok: true,
			json: async () =>
				opts
					? { saved: true }
					: { year: 2026, list_length: length, selected_ids: ids, albums },
		}),
	);
	vi.stubGlobal("fetch", mock);
	render(<Ranking />);
	return mock;
}
const button = (name: string) => screen.getByRole("button", { name });
const list = (name: string) => within(screen.getByRole("list", { name }));
it("starts empty, leaves a vacancy after removal and saves only explicit selections", async () => {
	const mock = setup([], 1);
	await screen.findByText("Zed");
	expect(list("In").queryAllByRole("listitem")).toHaveLength(0);
	expect(list("Out").getAllByRole("listitem")[0].textContent).toContain(
		"Alpha",
	);
	fireEvent.click(button("Add Zed"));
	await screen.findByText("Saved");
	expect((button("Add Aye") as HTMLButtonElement).disabled).toBe(true);
	fireEvent.click(button("Remove Zed"));
	await waitFor(() =>
		expect(mock).toHaveBeenLastCalledWith(
			"/rankings/2026",
			expect.objectContaining({
				method: "PUT",
				body: JSON.stringify({ album_ids: [], list_length: 1 }),
			}),
		),
	);
	expect(list("In").queryAllByRole("listitem")).toHaveLength(0);
	expect(list("Out").getAllByRole("listitem")).toHaveLength(3);
});
it("resizes without filling slots or silently dropping picks and filters Out independently", async () => {
	const mock = setup(["a", "b"]);
	await screen.findByText("Zed");
	const input = screen.getByLabelText("List size");
	fireEvent.change(input, { target: { value: "1" } });
	fireEvent.blur(input);
	expect(list("In").getAllByRole("listitem")).toHaveLength(2);
	expect(mock).toHaveBeenCalledTimes(1);
	fireEvent.change(input, { target: { value: "10" } });
	fireEvent.blur(input);
	await screen.findByText("Saved");
	expect(list("In").getAllByRole("listitem")).toHaveLength(2);
	fireEvent.change(screen.getByRole("searchbox"), { target: { value: "zzz" } });
	expect(screen.queryByText("Aye")).toBeNull();
	expect(list("In").getByText("First")).toBeTruthy();
});
it("keeps edits available to retry after a failed save", async () => {
	const mock = setup(["a"]);
	await screen.findByText("First");
	mock.mockRejectedValueOnce(new Error("offline"));
	fireEvent.click(button("Remove First"));
	fireEvent.click(await screen.findByRole("button", { name: "Retry save" }));
	await screen.findByText("Saved");
	expect(mock.mock.calls[1]).toEqual(mock.mock.calls[2]);
});

it("serializes rapid edits while the first save is still in flight", async () => {
	const mock = setup();
	await screen.findByText("Zed");
	let finish = () => {};
	const gate = new Promise<void>((resolve) => {
		finish = resolve;
	});
	mock.mockImplementationOnce(async () => {
		await gate;
		return { ok: true, json: async () => ({ saved: true }) };
	});
	fireEvent.click(button("Add Zed"));
	fireEvent.click(button("Add First"));
	await waitFor(() => expect(mock).toHaveBeenCalledTimes(2));
	expect(list("In").getAllByRole("listitem")).toHaveLength(2);
	finish();
	await screen.findByText("Saved");
	expect(
		mock.mock.calls
			.slice(1)
			.map(([, o]) => JSON.parse(String(o?.body)).album_ids),
	).toEqual([["b"], ["b", "a"]]);
});
