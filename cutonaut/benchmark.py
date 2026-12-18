"""Reproducible CLI benchmarks with decoded technical oracles."""
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import time

import numpy as np

from .asr_environment import MODEL_FILES, missing_model_files
from .common import CutonautError, digest, file_hash, read_json, write_json
from .media import ffmpeg, probe


SUITE = 1
EXPECTED_WARNINGS = {"ABRUPT_AUDIO", "BLACK_FRAMES", "CONTEXT_COVERAGE", "LONG_QUIET_SPAN", "REUSED_SOURCE"}
MARKERS = (253, 649, 2049)
CLIPS = ((500, 1500), (2000, 3400), (500, 1100))
CONTROL = ((0, 600), (600, 1600))


def synthetic_fixture(path):
    ffmpeg(["-f", "lavfi", "-i", "color=red:s=160x90:r=20:d=2",
            "-f", "lavfi", "-i", "color=black:s=160x90:r=20:d=2",
            "-f", "lavfi", "-i", r"aevalsrc=0.4*sin(2*PI*440*t)*lt(t\,2):s=48000:d=4",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a", "-c:v", "ffv1", "-threads", "1",
            "-c:a", "pcm_s16le", "-fflags", "+bitexact", "-flags:v", "+bitexact",
            "-map_metadata", "-1", path])


def storage(path):
    files = [item for item in path.rglob("*") if item.is_file()] if path.is_dir() else [path]
    return {"files": len(files), "bytes": sum(item.stat().st_size for item in files)}


def checked_items(result, stage):
    bad = [row for row in result["items"] if row["status"] != "ready"]
    if bad:
        raise CutonautError("BENCHMARK_EVIDENCE", f"{stage}: {len(bad)} evidence item(s) failed", exit_code=3)
    return result["items"]


class Cli:
    def __init__(self, directory, engine_python):
        self.prefix = [str(engine_python.resolve() if engine_python else sys.executable), "-m", "cutonaut"]
        self.cwd = directory if engine_python else None
        self.rows = {}

    def call(self, step, *args, project=None, profile=False, full=False):
        options = ["--json"]
        if profile:
            options.append("--profile")
        if full:
            options.append("--full")
        if project is not None:
            options += ["--project", str(project)]
        started = time.perf_counter()
        try:
            process = subprocess.run([*self.prefix, *options, *map(str, args)], cwd=self.cwd,
                                     capture_output=True, stdin=subprocess.DEVNULL, timeout=3600)
        except subprocess.TimeoutExpired as error:
            raise CutonautError("BENCHMARK_TIMEOUT", f"CLI stage timed out: {step}", exit_code=3) from error
        elapsed = round(time.perf_counter() - started, 6)
        try:
            result = json.loads(process.stdout)
        except ValueError as error:
            raise CutonautError("BENCHMARK_CLI", f"{step} produced no JSON reply (exit {process.returncode})",
                                exit_code=3) from error
        if process.returncode or not result.get("ok"):
            codes = ", ".join(row["code"] for row in result.get("errors", []))
            raise CutonautError("BENCHMARK_CLI", f"{step}: exit {process.returncode} {codes}", exit_code=3)
        row = {"wall_s": elapsed, "stdout_bytes": len(process.stdout), "stderr_bytes": len(process.stderr)}
        for key in ("performance", "cache", "processed_chunks", "cached_chunks"):
            if key in result:
                row[key] = result[key]
        for field in ("report_file", "package"):
            if field in result:
                row["artifacts"] = storage(Path(result[field]))
        if "report_file" in result:
            report = read_json(result["report_file"])
            row["cache"] = report.get("cache", row.get("cache", {}))
            if "output" in result:
                row["media_bytes"] = Path(result["output"]).stat().st_size
                row["encoder"] = report["profile"]["encoder"]
        self.rows[step] = row
        return result


def make_plan(base, folder, name, intervals, stream, shift):
    path = folder / f"{name}.json"
    write_json(path, {**base, "kind": "edit_plan", "plan_id": name,
                      "output": {"width": 320, "height": 320, "fps_num": 20},
                      "timeline": [{"clip_id": f"clip{i}", "source_id": "fixture",
                                    "in_ms": a + shift, "out_ms": b + shift, "audio_streams": [stream]}
                                   for i, (a, b) in enumerate(intervals)]})
    return path


def evidence_request(base, folder, name, items, *, detail="local", plan=None):
    path = folder / f"{name}.json"
    write_json(path, {**base, "kind": "evidence_request", "request_id": name, "detail": detail, "items": items,
                      **({"plan_id": plan.stem} if plan else {})})
    return path


def expected_pts(ms):
    return ((ms + 49) // 50) * 50


def timing_rows(reply, local=False):
    bundle = read_json(reply["response_file"])
    rows = []
    for item in bundle["items"]:
        if "frame" in item.get("metadata", {}):
            rows.append(item["metadata"]["frame"])
        elif item["id"] == "sheet":
            rows.extend(read_json(Path(reply["package"]) / item["files"][1]))
    return [{"requested_ms": row["requested_source_ms"], "decoded_ms": row["decoded_source_ms"],
             "delay_ms": None if row["decoded_source_ms"] is None else
                 row["decoded_source_ms"] - row["requested_source_ms"],
             **({} if local else {"expected_ms": expected_pts(row["requested_source_ms"]),
                                  "error_ms": None if row["decoded_source_ms"] is None else
                                  row["decoded_source_ms"] - expected_pts(row["requested_source_ms"])})}
            for row in rows]


def render_checks(path, folder):
    data = folder / "decoded-render.gray"
    ffmpeg(["-i", path, "-map", "0:v:0", "-vf", "scale=16:16,format=gray", "-threads", "1",
            "-f", "rawvideo", data])
    raw = data.read_bytes()
    data.unlink()
    blocks = [raw[i:i+256] for i in range(0, len(raw), 256)]
    black = [sum(block) / 256 <= 16 for block in blocks]
    return {"decoded_frames": len(black), "expected_frames": 60,
            "black_frames": sum(black), "expected_black_frames": 28,
            "black_state_changes_at_frames": [i for i in range(1, len(black)) if black[i] != black[i - 1]],
            "expected_changes_at_frames": [20, 48]}


def technical_checks(exact, draft, control, batch, output, folder):
    detail_path = Path(draft["package"]) / "join-timeline.json"
    detail = read_json(detail_path)
    cuts = [row["frame"] for row in detail["cuts"]]
    mapping = [row["source_start_ms"] for row in detail["mapping"] if row["kind"] == "video"]
    checks = render_checks(output, folder)
    pcm = folder / "decoded-mix.f32"
    ffmpeg(["-i", Path(draft["package"]) / "join-mix.wav", "-map", "0:a:0", "-f", "f32le", pcm])
    audio = np.fromfile(pcm, dtype="<f4").reshape(-1, 2)
    pcm.unlink()
    checks["decoded_audio_samples"] = len(audio)
    checks["mix_peak"] = {
        "before_cut": float(np.max(np.abs(audio[:48000]))),
        "quiet_span": float(np.max(np.abs(audio[48000:115200]))),
        "after_cut": float(np.max(np.abs(audio[115200:]))),
    }
    checks.update({"cut_frame_error": [value - target for value, target in zip(cuts, (20, 48))],
                   "source_start_error_ms": [value - target for value, target in zip(mapping, (500, 2000, 500))],
                   "audio_sample_grid_error": detail["end_sample"] - detail["first_sample"] - 144000})
    positive = set(draft["items"][0]["warning_counts"])
    batch_codes = {code for row in batch["items"] for code in row["warning_counts"]}
    negative = set(control["items"][0]["warning_counts"])
    setup, = [card for card in detail["cards"] if card["card_id"] == "setup"]
    clean = read_json(Path(control["package"]) / "join-timeline.json")
    clean_setup, = [card for card in clean["cards"] if card["card_id"] == "setup"]
    warnings = {"expected": sorted(EXPECTED_WARNINGS), "observed_draft": sorted(positive),
                "observed_cut_batch": sorted(batch_codes), "observed_control": sorted(negative),
                "missing_draft": sorted(EXPECTED_WARNINGS - positive),
                "missing_cut_batch": sorted(EXPECTED_WARNINGS - batch_codes),
                "false_positives_for_control": sorted(EXPECTED_WARNINGS & negative),
                "setup_coverage": {key: [setup[key], clean_setup[key]] for key in ("video_coverage", "audio_coverage")}}
    times = timing_rows(exact)
    okay = (len(times) == 19 and all(row["error_ms"] == 0 for row in times)
            and checks["cut_frame_error"] == [0, 0] and checks["source_start_error_ms"] == [0, 0, 0]
            and checks["audio_sample_grid_error"] == 0 and checks["decoded_audio_samples"] == 144000
            and checks["mix_peak"]["before_cut"] > .2 and checks["mix_peak"]["after_cut"] > .2
            and checks["mix_peak"]["quiet_span"] < 1e-5
            and checks["decoded_frames"] == 60 and checks["black_frames"] == 28
            and checks["black_state_changes_at_frames"] == [20, 48]
            and not (warnings["missing_draft"] or warnings["missing_cut_batch"] or warnings["false_positives_for_control"])
            and all(value == [0, 1] for value in warnings["setup_coverage"].values()))
    return {"passed": okay, "source_pts": times, "output_grid": checks, "warnings": warnings}


def trial(engine, folder, source, stream, *, encoder, shift, model, device, language, speech, field):
    folder.mkdir()
    project = folder / "project"
    engine.rows = {}
    initialized = engine.call("init", "init", project, "--id", "benchmark")
    engine.call("import", "import", source, "--id", "fixture", "--stream", stream, project=project)
    for name in ("cold", "warm"):
        analysis = engine.call(f"analysis_{name}", "analyze", "--source", "fixture", "--skip-asr", "--visual-review",
                               project=project, profile=True)
    analysis_id = analysis["analysis_id"]
    engine.rows["analysis_warm"]["artifacts"] = storage(project / "cache" / "analysis")
    if model is not None:
        source_id = "fixture"
        if speech is not None:
            engine.call("import_speech", "import", speech, "--id", "speech", project=project)
            source_id = "speech"
        language_option = ("--language", language) if language else ()
        for name in ("cold", "warm"):
            engine.call(f"asr_{name}", "analyze", "--source", source_id, "--require-asr", "--model", model,
                        "--device", device, *language_option, project=project, profile=True)
        engine.rows["asr_warm"]["artifacts"] = storage(project / "cache" / "analysis" / "asr")

    base = {"protocol_version": "1.2", "project_id": initialized["project_id"]}
    bound = {**base, "analysis_id": analysis_id}
    engine.call("overview", "export", analysis_id, "--protocol", "1.2", project=project)
    interval = {"source_id": "fixture", "start_ms": 1500 + shift, "end_ms": 2300 + shift}
    exact = None
    for detail, step in (("local", 500), ("exact", 50)):
        items = [{**interval, "id": "sheet", "type": "contact_sheet", "step_ms": step},
                 {**interval, "id": "audio", "type": "audio_events", "stream_index": stream}]
        if detail == "exact":
            items.extend({"source_id": "fixture", "id": f"at{i}", "type": "frame",
                          "start_ms": shift + stamp, "end_ms": shift + stamp + 180}
                         for i, stamp in enumerate(MARKERS))
        for mode in ("cold", "warm"):
            step_name = f"evidence_{detail}_{mode}"
            request = evidence_request(base, folder, step_name, items, detail=detail)
            reply = engine.call(step_name, "evidence", request, "--allow-media", project=project, profile=True)
            checked_items(reply, step_name)
            if detail == "exact":
                exact = reply

    draft = make_plan(bound, folder, "draft", CLIPS, stream, shift)
    chosen = []
    if not field:
        for name, lo, hi, links in (
            ("event", 700, 800, []),
            ("setup", 200, 400, [{"card_id": "event", "relation": "context_for", "uncertainty": "low"}]),
        ):
            card = folder / f"{name}.json"
            write_json(card, {**base, "kind": "event_card", "source_id": "fixture", "time_space": "SOURCE",
                              "card_id": name, "title": name, "start_ms": lo, "end_ms": hi, "links": links})
            engine.call(f"card_{name}", "event-card", "save", card, project=project)
        chosen = ["event"]
    engine.call("validate", "validate", draft, project=project)
    # Preview, preflight and render run before OUTPUT review populates render caches.
    for mode in ("first", "repeat"):
        engine.call(f"preview_{mode}", "preview", draft, "--encoder", encoder, "--start-ms", 0, "--end-ms", 1500,
                    "--output", folder / f"preview-{mode}.mp4", project=project, profile=True)
        engine.call(f"mix_{mode}", "audio-preflight", draft, project=project, profile=True)
    output = engine.call("render_first", "render", draft, "--encoder", encoder, "--output", folder / "final.mp4",
                         project=project, profile=True)
    engine.call("render_repeat", "render", draft, "--encoder", encoder, "--output", folder / "repeat.mp4",
                project=project, profile=True)
    card_options = [value for card in chosen for value in ("--card", card)]
    batch = engine.call("review_cuts", "review-cuts", draft, "--count", 2, *card_options, project=project, profile=True)
    checked_items(batch, "review_cuts")

    def output_review(plan, end):
        step_name = "output_" + plan.stem
        request = evidence_request(base, folder, step_name, [{"id": "join", "type": "output_review", "start_ms": 0,
                                    "end_ms": end, **({"card_ids": chosen} if chosen else {})}], plan=plan)
        result = engine.call(step_name, "evidence", request, "--plan", plan, "--allow-media",
                             project=project, profile=True)
        checked_items(result, step_name)
        return result

    review = output_review(draft, 3000)
    if field:
        correctness = {"passed": None, "source_pts": timing_rows(exact, local=True),
                       "observed_warnings": review["items"][0]["warning_counts"]}
    else:
        control_plan = make_plan(bound, folder, "control", CONTROL, stream, 0)
        control = output_review(control_plan, 1600)
        correctness = technical_checks(exact, review, control, batch, output["output"], folder)
    return {"stages": engine.rows, "correctness": correctness}


def benchmark(directory, *, engine_python=None, label=None, repeats=1, encoder="cpu", source=None,
              field_start=0, model=None, device="cpu", language=None, speech=None):
    if not 1 <= repeats <= 10:
        raise CutonautError("BENCHMARK_ARGUMENT", "Use 1 through 10 trials")
    if source is None and field_start:
        raise CutonautError("BENCHMARK_ARGUMENT", "--field-start-ms requires a local field source")
    if model and (missing_model_files(model) or (source is None and speech is None)):
        raise CutonautError("BENCHMARK_ARGUMENT", "Use a prepared local ASR model and --speech for synthetic benchmarks")
    if speech and not model:
        raise CutonautError("BENCHMARK_ARGUMENT", "--speech requires a prepared --model")
    model = model.resolve() if model else None
    speech = speech.resolve(strict=True) if speech else None
    directory = directory.resolve()
    field = source is not None
    source = source.resolve(strict=True) if source else directory / "synthetic.mkv"
    try:
        directory.mkdir(parents=True, exist_ok=False)
    except FileExistsError as error:
        raise CutonautError("BENCHMARK_EXISTS", "Use a fresh benchmark output directory") from error
    if not field:
        synthetic_fixture(source)
    raw = probe(source)
    stream = next((row["index"] for row in raw["streams"] if row["codec_type"] == "audio"), None)
    if stream is None or not any(row["codec_type"] == "video" for row in raw["streams"]):
        raise CutonautError("BENCHMARK_MEDIA", "The primary fixture needs video and an audio stream")
    if field_start < 0 or float(raw["format"].get("duration") or 0) * 1000 < field_start + 3400:
        raise CutonautError("BENCHMARK_MEDIA", "The fixture needs at least 3.4 seconds from the selected start")
    engine = Cli(directory, engine_python)
    doctor = engine.call("doctor", "doctor")
    if encoder == "nvenc" and not doctor["nvenc"]:
        raise CutonautError("BENCHMARK_BACKEND", "This installation did not pass the NVENC probe", exit_code=3)
    caps = engine.call("capabilities_compact", "capabilities")
    engine.call("capabilities_full", "capabilities", full=True)
    package = Path(doctor["installation"]["package"])
    identity = digest({path.name: file_hash(path) for path in sorted(package.glob("*.py"))})
    host = {key: doctor[key] for key in ("ffmpeg", "ffprobe", "gpus")}
    host.update({"platform": platform.platform(), "processor": platform.processor(), "logical_cpus": os.cpu_count()})
    settings = {"field": field, "fixture_sha256": file_hash(source), "field_start_ms": field_start,
                "encoder": encoder, "asr_device": device if model else None, "language": language if model else None,
                "asr_model": {name: file_hash(model / name) for name in MODEL_FILES} if model else None,
                "speech_sha256": file_hash(speech) if speech else None}
    report = {"kind": "cutonaut_benchmark", "suite_version": SUITE, "engine_version": caps["engine_version"],
              "engine_source_sha256": identity, "label": label, "machine": host, "settings": settings,
              "setup": engine.rows, "trials": []}
    target = directory / "benchmark.json"
    for index in range(repeats):
        report["trials"].append(trial(engine, directory / f"trial-{index + 1:02d}", source, stream, encoder=encoder,
                                      shift=field_start, model=model, device=device, language=language, speech=speech,
                                      field=field))
        write_json(target, report)
    if file_hash(source) != settings["fixture_sha256"] or (speech and file_hash(speech) != settings["speech_sha256"]):
        raise CutonautError("BENCHMARK_MEDIA_CHANGED", "Fixture bytes changed during the benchmark")
    totals = summarize_trials(report)
    passed = None if field else all(item["correctness"]["passed"] for item in report["trials"])
    return {"report_file": str(target), "trials": repeats, "correctness_passed": passed, "stages": totals}


def summarize_trials(report):
    grouped = {}
    for trial_row in report["trials"]:
        for name, stage in trial_row["stages"].items():
            grouped.setdefault(name, []).append(stage)
    return {name: {"median_wall_s": median(row["wall_s"] for row in rows),
                   "median_stdout_bytes": median(row["stdout_bytes"] for row in rows),
                   **({"median_artifact_bytes": median(row["artifacts"]["bytes"] for row in rows)}
                      if all("artifacts" in row for row in rows) else {}),
                   **({"median_media_bytes": median(row["media_bytes"] for row in rows)}
                      if all("media_bytes" in row for row in rows) else {}),
                   "trials": len(rows)}
            for name, rows in grouped.items()}


def compare_reports(baseline, candidate, *, backend_comparison=False):
    reports = [read_json(path, 64 * 1024**2) for path in (baseline, candidate)]
    if any(row.get("kind") != "cutonaut_benchmark" or row.get("suite_version") != SUITE for row in reports):
        raise CutonautError("BENCHMARK_REPORT", "Expected benchmark reports with the same supported suite version")
    ignore = {"encoder", "asr_device"} if backend_comparison else set()
    settings = [{key: value for key, value in row["settings"].items() if key not in ignore} for row in reports]
    if settings[0] != settings[1] or reports[0]["machine"] != reports[1]["machine"]:
        raise CutonautError("BENCHMARK_INCOMPARABLE", "Use identical fixture bytes, settings and machine fingerprint")
    reference, new = map(summarize_trials, reports)
    return {"suite_version": SUITE, "runs": [
        {"engine_version": row["engine_version"], "engine_source_sha256": row["engine_source_sha256"],
         "label": row["label"], "encoder": row["settings"]["encoder"], "asr_device": row["settings"]["asr_device"],
         "trials": len(row["trials"]), "correctness": [trial["correctness"]["passed"] for trial in row["trials"]]}
        for row in reports],
        "stages": {name: {"baseline": reference[name], "candidate": new[name],
                          "wall_speedup": round(reference[name]["median_wall_s"] / new[name]["median_wall_s"], 4)}
                   for name in sorted(reference.keys() & new.keys()) if new[name]["median_wall_s"] > 0},
        "only_in_baseline": sorted(reference.keys() - new.keys()),
        "only_in_candidate": sorted(new.keys() - reference.keys())}
