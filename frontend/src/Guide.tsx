import "./pages-tools.css";
import { Fragment } from "react";
import { PageHeader } from "./ui";

const FUNNEL = ["saved", "decide", "wanted", "acquire", "owned"];

export function Guide() {
	return (
		<div className="guide">
			<PageHeader title="Guide" />
			<p>
				mcm is a smart want-list for music. It watches the albums you save on
				Spotify, checks them against what you already own in your beets library,
				and turns them into small, clearable to-do lists — so the album you
				meant to buy doesn't quietly get forgotten. It is{" "}
				<strong>not a recommender</strong>: everything here started with you.
			</p>

			<h2>The loop</h2>
			<p className="funnel">
				<span className="sr-only">{FUNNEL.join(" → ")}</span>
				<span className="funnel-steps" aria-hidden="true">
					{FUNNEL.map((step, i) => (
						<Fragment key={step}>
							{i > 0 && <span className="funnel-arrow">→</span>}
							<span className="badge">{step}</span>
						</Fragment>
					))}
				</span>
			</p>
			<p>
				An album you save on Spotify lands in <strong>saved</strong>. Once
				you've had a chance to live with it, it surfaces in{" "}
				<strong>Decide</strong>, where you keep it (→ <strong>wanted</strong>)
				or drop it (→ <strong>dismissed</strong>). Wanted albums wait in{" "}
				<strong>Acquire</strong> until you buy and import them, at which point
				they become <strong>owned</strong>. Two side entrances: new releases
				from artists you keep show up as <strong>suggested</strong> (see
				Releases), and anything you drop goes to <strong>dismissed</strong> so
				it won't nag you again.
			</p>

			<h2>Decide</h2>
			<p>
				Your triage queue for saved albums. It opens on releases from this year;
				choose <strong>All albums</strong> to see the full backlog, including
				albums whose release year is unknown. Years come from Spotify and can
				refer to a reissue. For each album:
			</p>
			<ul>
				<li>
					<strong>Keep</strong> — you want it: moves to <strong>wanted</strong>{" "}
					and joins Acquire.
				</li>
				<li>
					<strong>Drop</strong> — not for you: moves to{" "}
					<strong>dismissed</strong>.
				</li>
				<li>
					<strong>Snooze</strong> — not sure yet: hides it for a while, then it
					comes back.
				</li>
			</ul>
			<p>
				For fast triage you can stay on the keyboard: the blue-marked row is the
				cursor — <strong>j</strong>/<strong>↓</strong> and <strong>k</strong>/
				<strong>↑</strong> move it, and <strong>y</strong> keeps,{" "}
				<strong>x</strong> drops, <strong>s</strong> snoozes. Dropping only
				dismisses it here — it never removes anything from your Spotify saves or
				your library.
			</p>

			<h2>Acquire</h2>
			<p>
				Your buy list — the albums you've decided you want but don't own yet.
				Each has a <strong>Bandcamp</strong> search link to go buy it. Once
				you've bought and imported it, it moves to Owned on its own (reconcile
				spots it in your library) — there's no separate "ordered" step to track.
			</p>
			<p>
				When an album lands in your library mcm normally notices by itself. But
				editions differ — you might own the deluxe when Spotify had the standard
				— so <strong>Mark owned…</strong> opens a box to{" "}
				<strong>search your library</strong> and link the want to the exact
				album (a sticky link reconcile won't undo), or mark it owned without a
				link if it's not in beets. If a want looks like something you already
				own, Acquire flags it (<em>possibly owned</em>) so you don't re-buy.
				This is why the loop can always be closed, even for albums MusicBrainz
				doesn't know.
			</p>

			<h2>Releases</h2>
			<p>
				New albums from artists you've kept before. Nothing that existed when an
				artist was first watched shows up here — only genuinely new releases.
				For each you can <strong>Save</strong> it (into the normal saved →
				decide flow) or send it straight to <strong>Want</strong> if you already
				know you want it.
			</p>

			<h2>Album lists</h2>
			<p>
				Paste someone's list, such as a year-end top 50, and mcm finds each
				album on Spotify and MusicBrainz and shows what you already own. An
				album on several lists appears once, with one status. Mark the rest{" "}
				<strong>Not interested</strong> or add them to <strong>Acquire</strong>.
				Nothing is saved to your Spotify library, and albums you haven't decided
				on stay out of your other worklists.
			</p>

			<h2>Import</h2>
			<p>
				Where finished downloads wait to be brought into your library. Completed
				Transmission torrents and files dropped into the watch folder (e.g. a
				Bandcamp zip) both appear here, matched to the want they satisfy where
				possible. One click on <strong>Import</strong> pulls the files in, adds
				them to beets, and the album flips to <strong>owned</strong> on its own.
				Downloads with no matching want can still be imported — they just become
				owned with no prior want.
			</p>

			<h2>Staying connected to Spotify</h2>
			<p>
				The status in the top bar tells you whether mcm is connected to Spotify
				and roughly when you'll need to <strong>reconnect</strong> (about every
				six months). This matters: if the connection lapses, every worklist
				quietly stops filling — no new saves, plays, or releases come in — so
				reconnect promptly when it asks.
			</p>

			<h2>How it works behind the scenes</h2>
			<p>
				mcm checks Spotify on a schedule for new saves, recent plays, and new
				releases from your artists. Ownership isn't something you set — it's{" "}
				<em>derived</em>: mcm regularly compares your want-list against your
				beets library and marks matches as owned (this is called reconcile).
				Nothing here is a recommendation engine and nothing is bought
				automatically — it only ever surfaces choices for you to make.
			</p>
		</div>
	);
}
