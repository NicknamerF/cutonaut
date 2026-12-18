"""Publish a comparable local set of short previews from independent CEP plans."""

import tempfile
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from .audio import mix_audio, pcm_input
from .common import digest, publication, write_json
from .media import ffmpeg
from .performance import measured
from .render import render
from .timeline import compile_plan, require
from .video import review_profile


@measured("preview_batch")
def preview_batch(project, plans, *, start_ms=0, end_ms=None, audio_only=False, encoder="cpu"):
    require(2 <= len(plans) <= 8, "PREVIEW_BATCH", "Supply 2..8 edit plans")
    require(encoder in {"cpu", "nvenc"}, "PREVIEW_BATCH", "Select one fixed encoder for the batch")
    timelines = [compile_plan(project, plan) for plan in plans]
    profile_keys = ("fps_num", "fps_den", "audio_channels", "audio_sample_rate_hz")
    if not audio_only:
        profile_keys += ("width", "height", "quality")
    profiles = [{k: tl.output[k] for k in profile_keys} for tl in map(review_profile, timelines)]
    require(all(profile == profiles[0] for profile in profiles), "PREVIEW_PROFILE",
            "Use matching review dimensions, FPS and audio settings for every variant")
    shortest = min(tl.duration for tl in timelines)
    end_ms = min(int(shortest), start_ms + 5000) if end_ms is None else end_ms
    require(0 <= start_ms < end_ms <= shortest and end_ms - start_ms <= 60000,
            "PREVIEW_RANGE", "Use a common OUTPUT window no longer than 60 seconds")
    tl = timelines[0]
    lo, hi = tl.frame(start_ms), tl.frame(end_ms)
    require(lo < hi, "PREVIEW_RANGE", "Range contains no frame")
    sample_lo, sample_hi = tl.sample(tl.frame_time(lo)), tl.sample(tl.frame_time(hi))
    base = project.root / "export" / "comparisons"
    target = base / ("ab-" + uuid4().hex)
    rows = []
    with publication(target, "publish comparison"):
        base.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".ab-", dir=base) as folder:
            stage = Path(folder) / "bundle"
            stage.mkdir()
            for index, timeline in enumerate(timelines, 1):
                started = time.monotonic()
                row = {"plan_id": timeline.plan["plan_id"], "plan_digest": digest(timeline.plan),
                       "file": f"variant-{index}.{'wav' if audio_only else 'mp4'}"}
                output = stage / row["file"]
                if audio_only:
                    with project.workspace() as work:
                        pcm, cache = mix_audio(timeline, project, Path(work), sample_lo, sample_hi)
                        ffmpeg([*pcm_input(pcm, timeline), "-c:a", "pcm_f32le", output])
                    row.update(cache=cache, backend="cpu")
                else:
                    # Identical comparison policy preserves the relative audition levels.
                    audition = replace(timeline, plan={**timeline.plan, "master_audio": {
                        "normalization": "off", "limiter": False}})
                    result = render(project, audition, output=output, preview=True, encoder=encoder,
                                    start_ms=start_ms, end_ms=end_ms, allow_cpu_fallback=False)
                    report = result["report"]
                    row.update(report=Path(result["report_file"]).name, cache=report["cache"],
                               backend=report["profile"]["encoder"], timings=report["timings"])
                row["elapsed_s"] = round(time.monotonic() - started, 3)
                rows.append(row)
            manifest = {
                "kind": "preview_comparison", "project_id": project.id, "time_space": "OUTPUT",
                "audio_only": audio_only, "mix_phase": "post_bus_pre_master", "profile": profiles[0],
                "start_ms": start_ms, "end_ms": end_ms, "start_frame": lo, "end_frame": hi,
                "start_sample": sample_lo, "end_sample": sample_hi, "variants": rows,
            }
            write_json(stage / "comparison.json", manifest)
            project.assert_stable()
            stage.rename(target)
    return {"package": str(target), "comparison_file": str(target / "comparison.json"), **manifest}
