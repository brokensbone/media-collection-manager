"""Read-only checks performed alongside the worker's Beets snapshot."""

from collections import defaultdict
from pathlib import Path

from .adapters.beets import BeetsAlbum, BeetsTrack

Findings = dict[str, list[str]]


def inspect_library(
    albums: list[BeetsAlbum], tracks: list[BeetsTrack], root: Path
) -> dict[str, Findings]:
    by_album: dict[str, list[BeetsTrack]] = defaultdict(list)
    recordings: dict[str, list[BeetsTrack]] = defaultdict(list)
    for track in tracks:
        by_album[track.beets_id].append(track)
        if track.recording_id:
            recordings[track.recording_id].append(track)
    results: dict[str, Findings] = {}
    for album in albums:
        issues: Findings = defaultdict(list)
        results[album.beets_id] = issues
        items = by_album[album.beets_id]
        if not album.artist.strip() or not album.title.strip():
            issues["Tags"].append("Missing album artist or title")
        if not items:
            issues["Incomplete"].append("No tracks indexed under the music root")
            continue
        discs: dict[int, list[BeetsTrack]] = defaultdict(list)
        folders: set[Path] = set()
        for item in items:
            discs[item.disc or 1].append(item)
            label = item.title.strip() or f"Item {item.item_id}"
            if not item.title.strip() or not item.track:
                issues["Tags"].append(f"{label} · missing title or track number")
            path = Path(item.path)
            if path.is_absolute() or ".." in path.parts:
                issues["Files"].append(f"{label} · invalid file reference")
                continue
            folders.add((root / path).parent)
            if not (root / path).is_file():
                issues["Files"].append(f"{label} · file missing")
            if item.recording_id and len(recordings[item.recording_id]) > 1:
                issues["Repeated recordings"].append(
                    f"{label} · {len(recordings[item.recording_id])} copies"
                )
        disc_totals = {t.disc_total for t in items if t.disc_total}
        last_disc = max([*discs, *disc_totals])
        if len(disc_totals) > 1 or last_disc > 999:
            issues["Tags"].append("Check disc numbering and totals")
        elif absent := sorted(set(range(1, last_disc + 1)) - discs.keys()):
            issues["Incomplete"].append(f"Missing discs {', '.join(map(str, absent))}")
        for disc, group in sorted(discs.items()):
            numbers = [t.track for t in group if t.track]
            totals = {t.total for t in group if t.total}
            if (
                len(numbers) != len(set(numbers))
                or len(totals) > 1
                or (totals and max(numbers, default=0) > max(totals))
            ):
                issues["Tags"].append(f"Disc {disc} · repeated number or conflicting track totals")
            last = max([*numbers, *totals], default=0)
            if last > 999:
                issues["Tags"].append(f"Disc {disc} · check track numbering")
                continue
            missing = sorted(set(range(1, last + 1)) - set(numbers))
            if missing:
                issues["Incomplete"].append(
                    f"Disc {disc} · missing numbers {', '.join(map(str, missing))}"
                )
        if not any(_has_cover(folder) for folder in folders):
            issues["Artwork"].append("No cover, folder or front image beside the tracks")
    return results


def _has_cover(folder: Path) -> bool:
    try:
        return any(
            p.stem.casefold() in {"cover", "folder", "front"}
            and p.suffix.casefold() in {".jpg", ".jpeg", ".png", ".webp"}
            and p.is_file()
            for p in folder.iterdir()
        )
    except OSError:
        return False


_LOSSY = {"MP3", "AAC", "OGG", "VORBIS", "OGG VORBIS", "OPUS", "MP2", "WMA"}


def audio_summaries(tracks: list[BeetsTrack]) -> dict[str, Findings]:
    """Group Beets' formatted tags. Normal VBR variation alone is not a quality change."""
    grouped: dict[str, list[BeetsTrack]] = defaultdict(list)
    for track in tracks:
        grouped[track.beets_id].append(track)
    result = {}
    for key, items in grouped.items():
        formats = {t.audio_format.upper() for t in items if t.audio_format}
        rates = sorted({t.kbps for t in items if t.kbps})
        samples = {t.sample_rate for t in items if t.sample_rate and t.sample_rate != "0kHz"}
        depths = {t.bit_depth for t in items if t.bit_depth}
        reasons = []
        if formats & _LOSSY:
            reasons.append("Lossy")
        if any(t.kbps and t.kbps < 192 and (t.audio_format or "").upper() in _LOSSY for t in items):
            reasons.append("Below 192 kbps")
        if max(len(formats), len(samples), len(depths)) > 1:
            reasons.append("Mixed quality")
        details = sorted(formats)
        if rates:
            display = str(rates[0]) if len(rates) == 1 else f"{rates[0]}–{rates[-1]}"
            details.append(f"{display} kbps")
        details.extend(sorted(samples))
        details.extend(f"{d}-bit" for d in sorted(depths))
        result[key] = {"details": details, "reasons": reasons}
    return result
