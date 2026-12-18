"""Compact global navigation derived from an analysis revision."""
from collections import Counter
from fractions import Fraction
from pathlib import Path
import tempfile

from .analysis import read_checkpoint, rows_for
from .analysis_cache import Checkpoints
from .common import CutonautError, write_json
from .audio_review import level_change
from .local_evidence import frame_artifacts

from .transcript_review import review_flags
from .visual_review import CHANGE_THRESHOLD


OVERVIEW_BINS = 24
OVERVIEW_FRAMES = 12


def overview(project, state, sources, parts, root, allow_media):
    cache = Checkpoints(project)
    sources_index = []
    part_counts = Counter(part["source_id"] for part in parts)
    media_files = []
    for source in sources:
        source_id = source["source_id"]
        duration = source["duration_ms"]
        step = (duration + OVERVIEW_BINS - 1) // OVERVIEW_BINS
        bins = [{"start_ms": start, "end_ms": min(start + step, duration), "scene_changes": 0, "audio": {}}
                for start in range(0, duration, step)]
        for row in rows_for(project, state, source_id, "event_list", 0, duration):
            stamp = row.get("timestamp_ms")
            if stamp is not None:
                bins[stamp // step]["scene_changes"] += 1
        entry = project.resource(source_id, ("source",))
        streams = state.get("audio_streams", {}).get(source_id, entry["audio_streams"])
        for stream in streams:
            stats = [{"windows": 0, "quiet_windows": 0, "peak_dbfs": None, "transcript_segments": 0,
                      "flagged_transcript_segments": 0, "level_changes": 0,
                      "near_full_scale_windows": 0}
                     for _ in bins]
            previous = None
            for row in rows_for(project, state, source_id, "audio_metrics", 0, duration, stream):
                bucket = stats[row["start_ms"] // step]
                bucket["windows"] += 1
                bucket["near_full_scale_windows"] += row.get("near_clip_fraction", 0) >= .01
                bucket["level_changes"] += previous is not None and level_change(previous, row, stream) is not None
                previous = row
                level, peak = row["rms_dbfs"], row["sample_peak_dbfs"]
                bucket["quiet_windows"] += level is None or level < -50
                if peak is not None:
                    old = bucket["peak_dbfs"]
                    bucket["peak_dbfs"] = peak if old is None else max(old, peak)
            for row in rows_for(project, state, source_id, "word_transcript", 0, duration, stream):
                bucket = stats[row["start_ms"] // step]
                bucket["transcript_segments"] += 1
                bucket["flagged_transcript_segments"] += bool(review_flags(row))
            for bucket, metrics in zip(bins, stats):
                bucket["audio"][str(stream)] = metrics
        visual_refs = [part["visual_samples"] for part in state["chunks"].get(source_id, [])
                       if part.get("visual_samples")]
        representatives = []
        if visual_refs:
            summaries = [{"samples": 0, "black_samples": 0, "identical_pairs": 0, "active_pairs": 0,
                          "peak_luma_difference": None} for _ in bins]
            tiles = [None] * OVERVIEW_FRAMES
            for ref in visual_refs:
                for row in read_checkpoint(cache.root, ref):
                    stamp = row["timestamp_ms"]
                    summary = summaries[stamp // step]
                    difference = row["luma_difference"]
                    summary["samples"] += 1
                    summary["black_samples"] += row["black_fraction"] >= .98
                    summary["identical_pairs"] += row["identical_to_previous"] is True
                    summary["active_pairs"] += (difference or 0) >= CHANGE_THRESHOLD
                    if difference is not None:
                        summary["peak_luma_difference"] = max(summary["peak_luma_difference"] or 0, difference)
                    tile = stamp * OVERVIEW_FRAMES // duration
                    mid = Fraction((2 * tile + 1) * duration, 2 * OVERVIEW_FRAMES)
                    # Prefer observable changes. Otherwise choose a sample near the tile midpoint.
                    rank = (difference if (difference or 0) >= CHANGE_THRESHOLD else 0, -abs(stamp - mid))
                    if tiles[tile] is None or rank > tiles[tile][0]:
                        tiles[tile] = rank, row
            for bucket, metrics in zip(bins, summaries):
                bucket["visual"] = metrics
            representatives = [
                {**row, "requested_source_ms": int(Fraction(row["source_time_ms"])),
                 "reason": "luma_change" if rank[0] else "interval_coverage"}
                for rank, row in (tile for tile in tiles if tile is not None)]
        record = {"source_id": source_id, "duration_ms": duration, "intervals": bins,
                  "review_part_count": part_counts[source_id]}
        if visual_refs:
            record["representatives"] = representatives
        if allow_media and source["video"]:
            item = {"id": "overview", "type": "contact_sheet", "start_ms": 0, "end_ms": duration,
                    "step_ms": (duration + OVERVIEW_FRAMES - 1) // OVERVIEW_FRAMES}
            folder = root / "overview-media" / source_id
            folder.mkdir(parents=True, exist_ok=True)
            try:
                with tempfile.TemporaryDirectory(prefix="overview-", dir=folder) as work:
                    files, _ = frame_artifacts(cache, entry, item, Path(work), "overview.jpg",
                                               representatives or None)
                    for file in files:
                        (Path(work) / file).replace(folder / file)
                record["frames"] = [f"overview-media/{source_id}/{file}" for file in files]
                media_files.extend(record["frames"])
            except CutonautError as error:
                record["frames_warning"] = error.code
        sources_index.append(record)
    filename = root / ("overview-media.json" if allow_media else "overview.json")
    write_json(filename, {"analysis_id": state["analysis_id"], "time_space": "SOURCE",
                          "analysis_manifest_file": "analysis_manifest.json",
                          "max_intervals_per_source": OVERVIEW_BINS,
                          "method": "Counts and peaks from analyzed tracks; change and quiet detectors are technical",
                          "sources": sources_index})
    return filename, media_files

