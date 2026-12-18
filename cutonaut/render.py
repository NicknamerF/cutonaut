import os
import shutil
import tempfile
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

from . import __version__
from .audio import measure_master, mix_audio, pcm_input
from .common import CutonautError, atomic_text, file_hash, notice, publication, timestamp, write_json
from .media import ffmpeg, hardware, media_input, probe, seconds
from .performance import measured
from .timeline import require
from .video import render_video, review_profile


def report_base(tl):
    return {"kind": "render_report", "protocol_version": tl.plan["protocol_version"],
            "project_id": tl.plan["project_id"], "analysis_id": tl.plan["analysis_id"], "plan_id": tl.plan["plan_id"],
            "render_id": "r_" + uuid.uuid4().hex[:16], "engine_version": __version__, "status": "failed",
            "output_duration_ms": None, "timeline": tl.mapping(), "audio_metrics": {}, "diagnostics": tl.warnings}


def quality_check(path, tl, frames):
    raw = probe(path)
    video = next((stream for stream in raw["streams"] if stream["codec_type"] == "video"), None)
    audio = next((stream for stream in raw["streams"] if stream["codec_type"] == "audio"), None)
    require(video and video["width"] == tl.output["width"] and video["height"] == tl.output["height"]
            and int(video.get("nb_frames", 0)) == frames, "VIDEO_QC",
            f"Expected {frames} frames at {tl.output['width']}x{tl.output['height']}; "
            f"got {video.get('nb_frames') if video else None} at "
            f"{video.get('width') if video else None}x{video.get('height') if video else None}")
    require(audio and audio["channels"] == tl.output["audio_channels"]
            and int(audio["sample_rate"]) == tl.sample_rate, "AUDIO_QC", "AAC profile differs from plan")
    duration = round(float(raw["format"]["duration"]) * 1000)
    require(abs(duration - float(tl.frame_time(frames))) <= max(2, 1024 * 1000 / tl.sample_rate),
            "DURATION_QC", "Container duration differs from compiled duration")
    require(abs(float(audio.get("start_time", 0)) - float(video.get("start_time", 0))) <= .002,
            "AV_OFFSET_QC", "Encoded streams start on different clocks")
    return duration, video, audio


def delivery(tl, staged, stage_file, work):
    spec = tl.plan.get("delivery", {})
    artifacts = []
    prefix = "delivery-"
    if "chapters" in spec:
        filename = prefix + "chapters.txt"
        atomic_text(stage_file(filename), "\n".join(timestamp(row["start_ms"]) + " " + row["title"].replace("\n", " ")
                                                for row in spec["chapters"]) + "\n")
        artifacts.append({"kind": "chapters", "file": filename})
    text = {item.id: item for track in tl.video for item in track.items if item.type == "text"}
    for row in spec.get("subtitles", []):
        fmt = row["format"]
        filename = f"{prefix}{row['artifact_id']}.{fmt}"
        cues = sorted((text[item_id] for item_id in row["item_ids"]), key=lambda item: item.start)
        lines = ["WEBVTT", ""] if fmt == "vtt" else []
        for i, cue in enumerate(cues, 1):
            sep = "," if fmt == "srt" else "."
            if fmt == "srt":
                lines.append(str(i))
            lines.append(f"{timestamp(int(cue.start), sep)} --> {timestamp(int(cue.end), sep)}")
            value = cue.options["text"]["content"]
            if fmt == "vtt":
                value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            lines.extend([value, ""])
        atomic_text(stage_file(filename), "\n".join(lines) + "\n")
        artifacts.append({"kind": "subtitles", "file": filename})
    for row in spec.get("stills", []):
        filename = f"{prefix}{row['artifact_id']}.{row['format']}"
        requested = row["timestamp_ms"] * tl.fps / 1000
        earlier = requested.numerator // requested.denominator
        frame = earlier + (requested - earlier > .5)
        frame = min(frame, tl.frame(tl.duration) - 1)
        # Seek slightly before the selected frame to avoid rounding to its successor.
        seek = max(0, tl.frame_time(frame) - .01)
        path = stage_file(filename)
        ffmpeg([*media_input(staged, seek), "-map", "0:v:0", "-frames:v", "1",
                "-threads", "1", "-update", "1", path])
        artifacts.append({"kind": "still", "file": filename, "actual_timestamp_ms": round(tl.frame_time(frame))})
    for row in spec.get("stems", []):
        name = row["artifact_id"]
        filename = f"{prefix}{name}.wav"
        ffmpeg([*pcm_input(work / f"stem-{name}.f32", tl), "-c:a", "pcm_f32le", stage_file(filename)])
        artifacts.append({"kind": "stem", "file": filename, "bus_ids": row["bus_ids"],
                          "format": "pcm_f32le", "mix_phase": "post_bus_pre_master"})
    return artifacts


@measured("render")
def render(project, tl, *, output=None, preview=False, start_ms=None, end_ms=None, encoder="auto", overwrite=False,
           allow_cpu_fallback=True):
    started = time.monotonic()
    suffix = "preview" if preview else "final"
    stem = tl.plan["plan_id"]
    output = project.safe_output(output or project.root / "output" / f"{stem}-{suffix}.mp4")
    require(output.suffix.lower() == ".mp4", "OUTPUT_FORMAT", "Output filename must end in .mp4")
    require(overwrite or not output.exists(), "OUTPUT_EXISTS", f"Use a new output path or --overwrite: {output}")
    with publication(output, "create destination directory for"):
        output.parent.mkdir(parents=True, exist_ok=True)
    report_path = project.safe_output(output.with_name(output.stem + ".report.json"))
    require(overwrite or not report_path.exists(), "OUTPUT_EXISTS", f"Render report already exists: {report_path}")
    if preview:
        tl = review_profile(tl)
    start = start_ms if start_ms is not None else 0
    require(start >= 0 and start < tl.duration, "RENDER_RANGE", "Start must lie within OUTPUT")
    end = end_ms if end_ms is not None else tl.duration
    require(start < end <= tl.duration, "RENDER_RANGE", "End must be after start and within OUTPUT")
    lo, hi = tl.frame(start), tl.frame(end)
    require(lo < hi, "RENDER_RANGE", "Range contains no frame")
    require(preview or (start == 0 and end == tl.duration), "RENDER_RANGE", "Use preview for a partial range")
    duration = tl.frame_time(hi-lo)
    decoded_audio = sum(float(item.duration) for track in tl.audio for item in track.items
                        if item.start < end and start < item.end and (item.streams or item.type in {"tone", "sequence_audio"}))
    pcm_rate = tl.sample_rate * tl.output["audio_channels"] * 4 / 1000
    stems = [] if preview else tl.plan.get("delivery", {}).get("stems", [])
    estimate = (128 * 1024**2 + int(float(duration) * (tl.output["width"] * tl.output["height"] / 260 + 1024))
                + int((float(duration) * (1 + 2 * len(stems)) + 2 * decoded_audio) * pcm_rate))
    for path in {project.root, output.parent}:
        require(shutil.disk_usage(path).free >= estimate, "DISK_SPACE",
                f"Need an estimated {estimate // 1024**2} MiB free at {path}")
    require("loudnorm" in hardware()["filters"], "FILTER_UNAVAILABLE", "FFmpeg needs loudnorm for true-peak QC")
    report = report_base(tl)
    report["profile"] = {**tl.output, "is_preview": preview, "output_start_frame": lo,
                         "output_end_frame": hi, "range_start_ms": float(tl.frame_time(lo))}
    phase = {}
    try:
        with project.workspace() as folder, ExitStack() as cleanup:
            work = Path(folder)
            staged = {}
            with publication(output, "create staging directory for"):
                if os.name != "nt":
                    stage = Path(cleanup.enter_context(
                        tempfile.TemporaryDirectory(prefix=".cutonaut-", dir=output.parent)))

            def stage_file(filename):
                if os.name == "nt":
                    # Create as a sibling so Windows applies the destination's file ACL.
                    with publication(output, f"stage {filename} for"):
                        fd, name = tempfile.mkstemp(prefix=".cutonaut-", suffix=Path(filename).suffix,
                                                    dir=output.parent)
                        path = Path(name)
                        cleanup.callback(path.unlink, missing_ok=True)
                        os.close(fd)
                else:
                    path = stage / filename
                staged[filename] = path
                return path

            partial = stage_file("render.mp4")
            begin = time.monotonic()
            concat, codec, video_cache = render_video(tl, project, work, lo, hi, encoder, allow_cpu_fallback)
            phase["video_s"] = round(time.monotonic() - begin, 3)
            sample_lo = tl.sample(tl.frame_time(lo))
            sample_hi = tl.sample(tl.frame_time(hi))
            notice("Mixing and measuring audio")
            begin = time.monotonic()
            pcm, audio_cache = mix_audio(tl, project, work, sample_lo, sample_hi, stems)
            phase["mix_s"] = round(time.monotonic() - begin, 3)
            report["cache"] = {**video_cache, **audio_cache}
            begin = time.monotonic()
            report["profile"].update(encoder=codec, ffmpeg=hardware()["ffmpeg"])

            def encode(chain):
                ffmpeg(["-f", "concat", "-safe", "0", "-protocol_whitelist", "file,pipe", "-i", concat,
                        *pcm_input(pcm, tl), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", chain,
                        "-c:a", "aac", "-b:a", "192k", "-video_track_timescale", str(tl.fps.numerator),
                        "-movflags", "+faststart", partial])

            report["audio_metrics"] = measure_master(tl, pcm, partial, encode)
            actual, video, audio = quality_check(partial, tl, hi-lo)
            report["output_duration_ms"] = actual
            report["fingerprint"] = file_hash(partial)
            report["profile"].update(frames=int(video["nb_frames"]), audio_start_seconds=audio.get("start_time"))
            phase["master_and_qc_s"] = round(time.monotonic() - begin, 3)
            begin = time.monotonic()
            artifacts = [] if preview else delivery(tl, partial, stage_file, work)
            replacements = []
            for artifact in artifacts:
                filename = artifact["file"]
                target_file = project.safe_output(output.with_name(output.stem + "-" + filename))
                require(overwrite or not target_file.exists(), "OUTPUT_EXISTS", f"Delivery artifact exists: {target_file}")
                artifact["file"] = target_file.name
                replacements.append((staged[filename], target_file))
            report["artifacts"] = [{"kind": "video", "file": output.name}, *artifacts]
            report["status"] = "warning" if tl.warnings else "success"
            phase["delivery_s"] = round(time.monotonic() - begin, 3)
            report["timings"] = {**phase, "elapsed_s": round(time.monotonic() - started, 3)}
            project.assert_stable()
            for source, target in [*replacements, (partial, output)]:
                with publication(target, "publish"):
                    source.replace(target)
            with publication(report_path, "publish"):
                write_json(report_path, report)
    except (CutonautError, OSError, KeyboardInterrupt) as error:
        report["status"] = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        report["output_duration_ms"] = None
        failure = error.diagnostic() if isinstance(error, CutonautError) else {
            "severity": "error", "code": "CANCELLED" if isinstance(error, KeyboardInterrupt) else "IO_ERROR",
            "message": str(error) or "Cancelled", "path": "",
        }
        failure["message"] = project.redact(failure["message"], [output.parent])
        report["diagnostics"] = [*report["diagnostics"], failure]
        report["timings"] = {**phase, "elapsed_s": round(time.monotonic() - started, 3)}
        failure_path = output.with_name(output.stem + "." + report["render_id"] + ".report.json")
        try:
            write_json(failure_path, report)
            error.report_file = str(failure_path)
            notice(f"Render report: {failure_path}")
        except OSError:
            pass
        raise
    return {"output": str(output), "report_file": str(report_path), "report": report}
