import { useEffect, useState } from "react";
import { fetchJson } from "./api";
import { matchesQuery } from "./filter";
import { useQuery } from "./hashState";
import {
	EmptyState,
	ErrorState,
	FilterBox,
	Loading,
	PageHeader,
	Segmented,
} from "./ui";

type Finding = {
	id: string;
	artist: string;
	title: string;
	issues: Record<string, string[]>;
};
type Report = {
	checked_at: string | null;
	albums: number;
	findings: Finding[];
};
const categories = [
	"All",
	"Files",
	"Incomplete",
	"Tags",
	"Artwork",
	"Repeated recordings",
];

export function CollectionHealth() {
	const [report, setReport] = useState<Report | null>(null);
	const [failed, setFailed] = useState(false);
	const [retry, setRetry] = useState(0);
	const [category, setCategory] = useState("All");
	const [limit, setLimit] = useState(50);
	const query = useQuery();
	// biome-ignore lint/correctness/useExhaustiveDependencies: retry repeats the request
	useEffect(() => {
		let live = true;
		fetchJson<Report>("/library/health")
			.then((data) => live && setReport(data))
			.catch(() => live && setFailed(true));
		return () => {
			live = false;
		};
	}, [retry]);
	if (failed)
		return (
			<ErrorState
				what="collection health"
				onRetry={() => {
					setFailed(false);
					setRetry((n) => n + 1);
				}}
			/>
		);
	if (!report) return <Loading rows={5} />;
	if (!report.checked_at)
		return (
			<>
				<PageHeader title="Collection health" />
				<EmptyState title="No health report yet. Check the music directory and wait for a library refresh." />
			</>
		);
	const rows = report.findings.filter((row) =>
		matchesQuery(
			[row.artist, row.title, ...Object.values(row.issues).flat()].join(" "),
			query,
		),
	);
	const filtered = (key: string) =>
		key === "All" ? rows : rows.filter((r) => r.issues[key]);
	const shown = filtered(category);
	return (
		<>
			<PageHeader
				title="Collection health"
				filter={<FilterBox placeholder="Filter artist, album or finding" />}
			/>
			<p className="state-inline">
				{report.findings.length} of {report.albums} albums flagged · Checked{" "}
				{new Date(report.checked_at).toLocaleString()}
			</p>
			<p className="state-inline">
				Checks use Beets tags, indexed files and cover images beside tracks.
				Repeated MusicBrainz recordings can be intentional across editions.
			</p>
			<div className="health-filters">
				<Segmented
					ariaLabel="Health checks"
					value={category}
					onChange={(c) => {
						setCategory(c);
						setLimit(50);
					}}
					options={categories.map((c) => ({
						value: c,
						label: c,
						count: filtered(c).length,
					}))}
				/>
			</div>
			{!shown.length ? (
				<EmptyState
					title={
						report.findings.length
							? "No albums match these filters."
							: "No issues found in this snapshot."
					}
				/>
			) : (
				<ul className="health-results">
					{shown.slice(0, limit).map((r) => (
						<li key={r.id}>
							<a href={`#owned?sel=${encodeURIComponent(r.id)}`}>
								{r.artist || "Unknown artist"} — {r.title || "Untitled"}
							</a>
							{Object.entries(r.issues)
								.filter(([k]) => category === "All" || category === k)
								.map(([k, details]) => (
									<div key={k}>
										<strong>{k}</strong> · {details.join(" · ")}
									</div>
								))}
						</li>
					))}
				</ul>
			)}
			{shown.length > limit && (
				<button type="button" onClick={() => setLimit((n) => n + 50)}>
					Show more ({shown.length - limit} remaining)
				</button>
			)}
		</>
	);
}
