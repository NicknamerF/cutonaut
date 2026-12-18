"""Compact global navigation derived from an analysis revision."""
from collections import Counter
from pathlib import Path
import tempfile

from .analysis import rows_for
from .analysis_cache import Checkpoints
from .common import CutonautError, write_json
from .audio_review import level_change
from .local_evidence import frame_artifacts

from .transcript_review import review_flags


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
        record = {"source_id": source_id, "duration_ms": duration, "intervals": bins,
                  "review_part_count": part_counts[source_id]}
        if allow_media and source["video"]:
            item = {"id": "overview", "type": "contact_sheet", "start_ms": 0, "end_ms": duration,
                    "step_ms": (duration + OVERVIEW_FRAMES - 1) // OVERVIEW_FRAMES}
            folder = root / "overview-media" / source_id
            folder.mkdir(parents=True, exist_ok=True)
            try:
                with tempfile.TemporaryDirectory(prefix="overview-", dir=folder) as work:
                    files, _ = frame_artifacts(cache, entry, item, Path(work), "overview.jpg")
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

