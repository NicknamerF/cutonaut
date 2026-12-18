"""Inspect source levels and the planned mix without rendering video."""

import shutil
import tempfile
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import numpy as np

from .analysis_cache import Checkpoints
from .audio import loudness, measure_master, mix_audio, pcm_input
from .common import publication, write_json
from .media import ffmpeg, hardware, media_input, seconds
from .output_mapping import source_map
from .performance import measured
from .timeline import require


@measured("source_level_measurement")
def source_levels(project, mapped, voice_target):
    cache = Checkpoints(project)
    rows = []
    for span in mapped:
        if span.kind != "audio":
            continue
        low, high = span.bounds
        for stream in span.item.streams:
            entry = span.item.entry
            _, metrics = cache.json(
                "local", ["ebu-r128-v1", entry["fingerprint"], stream, int(low) if low.denominator == 1 else str(low),
                 int(high) if high.denominator == 1 else str(high)],
                lambda: loudness([*media_input(entry["path"], low), "-map", f"0:{stream}"],
                                 f"aresample=48000:async=1:first_pts=0,apad,atrim=duration={seconds(high-low)}"))
            metrics = {**metrics, "lra": metrics["lra"] if high - low >= 3000 and metrics["lufs"] is not None else None}
            row = {**span.document(), "stream_index": stream, "metrics": metrics,
                   "configured_stream_gain_db": span.item.options.get("stream_gains", {}).get(stream, 0)}
            if voice_target is not None and metrics["lufs"] is not None:
                row["suggested_gain_to_voice_target_db"] = round(voice_target - metrics["lufs"], 2)
            rows.append(row)
    return rows, dict(cache.stats)


def level_changes(tl, pcm, sample_lo):
    """Report large changes between 400 ms pre-master RMS windows."""
    step = tl.sample_rate * 2 // 5
    width = tl.output["audio_channels"]
    previous = None
    changes = []
    with pcm.open("rb") as stream:
        index = 0
        while len(signal := np.fromfile(stream, dtype="<f4", count=step * width)) == step * width:
            level = 10 * np.log10(max(1e-12, float(np.mean(signal ** 2))))
            if previous is not None and max(previous, level) >= -40 and abs(level - previous) >= 12:
                changes.append({"code": "LEVEL_JUMP", "output_ms": (sample_lo + index * step) * 1000 / tl.sample_rate,
                                "from_rms_dbfs": round(previous, 2), "to_rms_dbfs": round(level, 2),
                                "delta_db": round(level - previous, 2)})
            previous = level
            index += 1
    return changes


@measured("audio_preflight")
def audio_preflight(project, timeline, *, start_ms=0, end_ms=None, buses=(), voice_target=None, allow_media=False):
    started = time.monotonic()
    tl = replace(timeline, warnings=list(timeline.warnings))
    end_ms = tl.duration if end_ms is None else end_ms
    require(0 <= start_ms < end_ms <= tl.duration, "AUDIO_PREFLIGHT_RANGE", "Use a nonempty interval in OUTPUT")
    require(len(buses) == len(set(buses)) and set(buses) <= tl.buses.keys(), "UNKNOWN_BUS",
            "Select distinct declared buses")
    require(voice_target is None or -36 <= voice_target <= -10, "VOICE_TARGET", "Use -36..-10 LUFS")
    lo, hi = tl.frame(start_ms), tl.frame(end_ms)
    require(lo < hi, "AUDIO_PREFLIGHT_RANGE", "Interval contains no frame")
    low, high = tl.frame_time(lo), tl.frame_time(hi)
    sample_lo, sample_hi = tl.sample(low), tl.sample(high)
    stems = [{"bus_ids": [name], "artifact_id": str(index)} for index, name in enumerate(buses)]
    mapped = source_map(tl, low, high)
    bytes_per_sample = tl.output["audio_channels"] * 4
    estimate = 64 * 1024**2 + (sample_hi - sample_lo) * bytes_per_sample * (2 + len(stems))
    items = {id(span.item): span.item for span in mapped if span.kind == "audio"}
    estimate += sum(tl.sample(item.duration) * bytes_per_sample * 2 for item in items.values())
    require(shutil.disk_usage(project.root).free >= estimate, "DISK_SPACE",
            f"Need an estimated {estimate // 1024**2} MiB for audio preflight")
    base = project.root / "export" / "audio-preflight"
    target = base / ("audio-" + uuid4().hex)
    timings = {}
    with publication(target, "publish audio preflight"):
        base.mkdir(exist_ok=True)
        with project.workspace() as folder, tempfile.TemporaryDirectory(prefix=".preflight-", dir=base) as staging:
            stage = Path(staging) / "bundle"
            stage.mkdir()
            work = Path(folder)
            begin = time.monotonic()
            pcm, mix_cache = mix_audio(tl, project, work, sample_lo, sample_hi, stems)
            timings["mix_s"] = round(time.monotonic() - begin, 3)
            begin = time.monotonic()
            aac = (stage if allow_media else work) / "master.m4a"

            def encode(chain):
                ffmpeg([*pcm_input(pcm, tl), "-af", chain, "-c:a", "aac", "-b:a", "192k", aac])

            metrics = measure_master(tl, pcm, aac, encode)
            if high - low < 3000 or metrics["pre_master_lufs"] is None:
                metrics["pre_master_lra_lu"] = None
            if high - low < 3000 or metrics["final_lufs"] is None:
                metrics["final_lra_lu"] = None
            timings["master_s"] = round(time.monotonic() - begin, 3)
            begin = time.monotonic()
            sources, source_cache = source_levels(project, mapped, voice_target)
            by_bus = {}
            for name, spec in zip(buses, stems):
                result = loudness(pcm_input(work / f"stem-{spec['artifact_id']}.f32", tl))
                if high - low < 3000 or result["lufs"] is None:
                    result["lra"] = None
                by_bus[name] = result
            changes = level_changes(tl, pcm, sample_lo)
            timings["measurements_s"] = round(time.monotonic() - begin, 3)
            timings["elapsed_s"] = round(time.monotonic() - started, 3)
            report = {"kind": "audio_preflight", "project_id": project.id, "plan_id": tl.plan["plan_id"],
                      "time_space": "OUTPUT", "start_frame": lo, "end_frame": hi, "start_sample": sample_lo,
                      "end_sample": sample_hi, "start_ms": float(low), "end_ms": float(high),
                      "audio_metrics": metrics, "backend": {"mix": "cpu", "master": "ffmpeg_aac_cpu",
                                                           "ffmpeg": hardware()["ffmpeg"]},
                      "source_fragments": sources, "buses": by_bus, "level_changes": changes,
                      "voice_target_lufs": voice_target, "cache": {**mix_cache, "source_metrics": source_cache},
                      "artifacts": [aac.name] if allow_media else [], "timings": timings, "diagnostics": tl.warnings,
                      "warning_counts": dict(Counter(row["code"] for row in [*tl.warnings, *changes]))}
            write_json(stage / "audio-preflight.json", report)
            project.assert_stable()
            stage.rename(target)
    return {**report, "report_file": str(target / "audio-preflight.json")}
