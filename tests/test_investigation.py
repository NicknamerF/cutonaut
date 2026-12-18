import json
import os

import numpy as np
from PIL import Image
import pytest
import subprocess
import sys
from pathlib import Path

from cutonaut.media import ffmpeg, probe
from cutonaut.common import file_hash
from cutonaut.project import Project


def cli(project, *args):
    result = subprocess.run([sys.executable, "-m", "cutonaut", "--project", str(project.root),
                             "--json", *map(str, args)], check=True, capture_output=True, encoding="utf-8")
    return json.loads(result.stdout)


def multistream(tmp_path):
    source = tmp_path / "multistream.mkv"
    ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=10",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
            "-f", "lavfi", "-i", "sine=f=440:r=16000",
            "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "2:a",
            "-t", "10", "-c:v", "libx264", "-c:a", "pcm_s16le", source])
    project = Project.init(tmp_path / "project")
    project.register(source, media_id="test")
    return project


def test_survey_all_streams_including_unselected_tracks(tmp_path):
    project = multistream(tmp_path)
    output = cli(project, "survey-audio", "test")
    report = json.loads(Path(output["survey_file"]).read_text(encoding="utf-8"))
    silent, tone, duplicate = report["tracks"]
    assert silent["stream_index"] == 1
    assert silent["samples"][0]["silence_fraction"] == 1
    assert silent["samples"][0]["rms_dbfs"] is None
    assert tone["samples"][0]["sample_peak_dbfs"] > -20
    assert tone["possible_duplicates"] == [duplicate["stream_index"]]
    assert len(tone["samples"]) == 5 and tone["samples"][-1]["end_ms"] == 10000
    assert report["recommendations"]["asr_review_order"] == [2, 3, 1]
    assert report["recommendations"]["mix_audition"] == [1, 2, 3]
    assert tone["speech_indication"] == "not_assessed"

def test_independent_checkpoints_refresh_and_prune(tmp_path):
    project = multistream(tmp_path)
    base = ("analyze", "--source", "test", "--skip-asr")
    first = cli(project, *base, "--stream", 1)
    assert first["cache"] == {"visual": {"hits": 0, "misses": 1}, "audio": {"hits": 0, "misses": 1}}
    switched = cli(project, *base, "--stream", 1, "--stream", 2)
    assert switched["cache"] == {"visual": {"hits": 1, "misses": 0}, "audio": {"hits": 1, "misses": 1}}
    repeated = cli(project, *base, "--stream", 1, "--stream", 2)
    assert repeated["analysis_id"] == switched["analysis_id"]
    assert repeated["processed_chunks"] == 0
    refreshed = cli(project, *base, "--stream", 1, "--refresh", "audio")
    assert refreshed["cache"]["visual"]["hits"] == 1
    assert refreshed["cache"]["audio"]["misses"] == 1
    validation = project.root / "cache" / "validation"
    validation.mkdir()
    details = validation / ("a" * 64 + ".json")
    details.write_text("{}", encoding="utf-8")
    assert cli(project, "cache", "info", "--group", "validation")["bytes"] == 2
    assert cli(project, "cache", "prune", "--group", "validation", "--max-bytes", 0)["removed_files"] == 1
    assert not details.exists()
    assert cli(project, "cache", "prune", "--group", "audio", "--max-bytes", 0)["bytes"] == 0
    assert project.analysis(first["analysis_id"])["sources"] == ["test"]
    resumed = cli(project, *base, "--stream", 1)
    assert resumed["cache"] == {"visual": {"hits": 1, "misses": 0}, "audio": {"hits": 0, "misses": 1}}


def test_asr_cache_keys_isolate_model_backend_and_stream(tmp_path, monkeypatch):
    from cutonaut import analysis

    project = multistream(tmp_path)
    model = tmp_path / "model"
    model.mkdir()
    for name in ("model.bin", "config.json", "tokenizer.json"):
        (model / name).write_bytes(b"fixture")
    monkeypatch.setattr(analysis.importlib.metadata, "version", lambda _: "fixture")
    constructed = []

    class Backend:
        fallback_reason = None

        def __init__(self, _model, device, *_):
            self.device = device
            self.compute_type = "int8_float16" if device == "cuda" else "int8"
            constructed.append(device)

        def transcribe(self, _pcm):
            return [], "en"

        def close(self):
            pass

    monkeypatch.setattr(analysis, "Transcriber", Backend)
    kwargs = {"sources": ["test"], "streams": [2], "model": model}
    first = analysis.analyze(project, device="cpu", **kwargs)
    assert first["cache"]["asr"]["misses"] == 1
    assert analysis.analyze(project, device="cpu", **kwargs)["cache"]["asr"]["hits"] == 1
    assert constructed == ["cpu"]
    switched = analysis.analyze(project, device="cuda", **kwargs)
    assert switched["cache"]["asr"]["misses"] == 1
    assert switched["cache"]["audio"]["hits"] == switched["cache"]["visual"]["hits"] == 1
    (model / "model.bin").write_bytes(b"new")
    updated = analysis.analyze(project, device="cpu", **kwargs)
    assert updated["cache"]["asr"]["misses"] == 1
    assert updated["cache"]["audio"]["hits"] == updated["cache"]["visual"]["hits"] == 1

def local_request(project, tmp_path, name, items, **options):
    path = tmp_path / (name + ".json")
    path.write_text(json.dumps({"kind": "evidence_request", "protocol_version": "1.2",
                                "project_id": project.id, "request_id": name, "items": items, **options}), encoding="utf-8")
    return path


def test_local_evidence_batch_without_analysis(tmp_path):
    project = multistream(tmp_path)
    source = tmp_path / "multistream.mkv"
    before = file_hash(source)
    base = {"source_id": "test", "start_ms": 1050, "end_ms": 2200}
    items = [
        {**base, "type": "frame", "id": "still"},
        {**base, "type": "contact_sheet", "id": "sheet", "step_ms": 500},
        {**base, "type": "audio_excerpt", "id": "sound", "stream_index": 2},
        {**base, "type": "video_excerpt", "id": "motion", "stream_index": 2},
        {**base, "type": "audio_metrics", "id": "levels", "stream_index": 2},
        {**base, "type": "event_list", "id": "events", "start_ms": 5000, "end_ms": 6000},
        {**base, "type": "frame", "id": "bad", "source_id": "unregistered"},
    ]
    refused = cli(project, "evidence", local_request(project, tmp_path, "no_media", items))
    assert [row["status"] for row in refused["items"]] == ["refused"] * 4 + ["ready", "ready", "refused"]
    result = cli(project, "evidence", local_request(project, tmp_path, "local", items), "--allow-media")
    assert [row["status"] for row in result["items"]] == ["ready"] * 6 + ["refused"]
    assert "analysis_id" not in result
    root = Path(result["package"])
    report = json.loads((root / "evidence_response.json").read_text(encoding="utf-8"))
    assert report["items"][0]["metadata"]["frame"]["decoded_source_ms"] == 1100
    assert report["items"][3]["metadata"]["audio_stream_index"] == 2
    with Image.open(root / "still.jpg") as frame:
        assert np.asarray(frame).std() > 10
    with Image.open(root / "sheet.jpg") as sheet:
        assert sheet.size == (600, 130)
    stamps = json.loads((root / "sheet-index.json").read_text(encoding="utf-8"))
    assert [row["decoded_source_ms"] for row in stamps] == [1100, 1600, 2100]
    for name in ("sound.m4a", "motion.mp4"):
        pcm = tmp_path / "decoded.f32"
        ffmpeg(["-i", root / name, "-map", "0:a:0", "-ac", "1", "-f", "f32le", pcm])
        assert np.std(np.fromfile(pcm, dtype="<f4")) > .05
    assert len(probe(root / "motion.mp4")["streams"]) == 2
    levels = json.loads((root / "levels.json").read_text(encoding="utf-8"))
    assert 1050 == levels[0]["start_ms"] < levels[-1]["end_ms"] == 2200
    assert file_hash(source) == before
    assert not list((project.root / "cache" / "analysis" / "manifests").glob("*.json"))
    retry = cli(project, "evidence", local_request(project, tmp_path, "retry", items), "--allow-media")
    assert retry["cache"]["frames"] == {"hits": 4, "misses": 0}
    assert retry["cache"]["local"] == {"hits": 3, "misses": 0}


@pytest.mark.skipif(not os.environ.get("CUTONAUT_TEST_SPEECH") or not os.environ.get("CUTONAUT_ASR_MODEL"),
                    reason="requires local synthetic speech and Faster Whisper weights")
def test_local_transcript_before_global_analysis(tmp_path):
    speech = Path(os.environ["CUTONAUT_TEST_SPEECH"])
    project = Project.init(tmp_path / "speech-project")
    entry = project.register(speech, media_id="speech")
    end = entry["metadata"]["duration_ms"]
    item = {"source_id": "speech", "type": "word_transcript", "id": "words",
            "stream_index": 0, "start_ms": 250, "end_ms": end}
    options = ("--model", os.environ["CUTONAUT_ASR_MODEL"], "--device", "cpu", "--language", "en")
    out = cli(project, "evidence", local_request(project, tmp_path, "speech", [item]), *options)
    assert out["items"][0]["status"] == "ready"
    rows = json.loads((Path(out["package"]) / "words.json").read_text(encoding="utf-8"))
    assert sum(len(row["words"]) for row in rows) > 5
    assert all(250 <= word["start_ms"] <= word["end_ms"] <= end for row in rows for word in row["words"])
    retry = cli(project, "evidence", local_request(project, tmp_path, "speech_repeat", [item]), *options)
    assert retry["cache"]["asr"] == {"hits": 1, "misses": 0}

def test_semantic_zoom_overview_and_exact_evidence(tmp_path):
    source = tmp_path / "cut-and-pause.mkv"
    ffmpeg(["-f", "lavfi", "-i", "color=black:s=160x90:r=25:d=1",
            "-f", "lavfi", "-i", "color=white:s=160x90:r=25:d=11",
            "-f", "lavfi", "-i", r"aevalsrc=if(between(t\,0.8\,1.3)\,0\,0.1*sin(2*PI*440*t)):s=16000:d=12",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-c:a", "pcm_s16le", source])
    project = Project.init(tmp_path / "zoom-project")
    project.register(source, media_id="test")
    analysis = cli(project, "analyze", "--skip-asr")
    revision = analysis["analysis_id"]
    global_text = cli(project, "export", revision)
    index = json.loads(Path(global_text["overview_file"]).read_text(encoding="utf-8"))
    indexed = index["sources"][0]
    assert len(indexed["intervals"]) <= 24
    assert indexed["intervals"][0]["start_ms"] == 0
    assert indexed["intervals"][-1]["end_ms"] == 12000
    assert sum(row["audio"]["1"]["windows"] for row in indexed["intervals"]) == 48
    assert sum(row["scene_changes"] for row in indexed["intervals"]) == 1
    assert "frames" not in indexed
    enriched = cli(project, "export", revision, "--allow-media")
    index = json.loads(Path(enriched["overview_file"]).read_text(encoding="utf-8"))
    images, timings = (Path(enriched["package"]) / name for name in index["sources"][0]["frames"])
    with Image.open(images) as sheet:
        assert np.asarray(sheet).std() > 25
    assert len(json.loads(timings.read_text(encoding="utf-8"))) <= 12
    assert enriched["package"] != global_text["package"]

    base = {"source_id": "test", "start_ms": 700, "end_ms": 1500}
    items = [
        {**base, "type": "event_list", "id": "cues", "stream_index": 1},
        {**base, "type": "audio_metrics", "id": "audio", "stream_index": 1},
        {**base, "type": "contact_sheet", "id": "dense", "step_ms": 40, "start_ms": 960, "end_ms": 1120},
    ]
    local = cli(project, "evidence", local_request(project, tmp_path, "local_zoom", items), "--allow-media")
    assert local["items"][2]["status"] == "refused"
    exact = cli(project, "evidence", local_request(project, tmp_path, "exact", items, detail="exact"), "--allow-media")
    root = Path(exact["package"])
    assert exact["detail"] == "exact"
    assert all(row["status"] == "ready" for row in exact["items"])
    cues = json.loads((root / "cues.json").read_text(encoding="utf-8"))
    visual, = (row for row in cues if row["type"] == "visual_change_candidate")
    pause, = (row for row in cues if row["type"] == "silence")
    assert visual["timestamp_ms"] == 1000
    assert (pause["start_ms"], pause["end_ms"]) == (800, 1300)
    metrics = json.loads((root / "audio.json").read_text(encoding="utf-8"))
    assert len(metrics) == 40
    assert metrics[0]["end_ms"] - metrics[0]["start_ms"] == 20
    frames = json.loads((root / "dense-index.json").read_text(encoding="utf-8"))
    assert [row["decoded_source_ms"] for row in frames] == [960, 1000, 1040, 1080]
    with Image.open(root / "dense.jpg") as sheet:
        pixels = np.asarray(sheet)
        assert np.mean(pixels[20:100, 25:175]) < 20
        assert np.mean(pixels[20:100, 225:375]) > 220

    over_limit = [{**base, "id": "too_long", "type": "event_list", "start_ms": 0, "end_ms": 11000}]
    refused = cli(project, "evidence", local_request(project, tmp_path, "too_long", over_limit, detail="exact"))
    assert refused["items"][0]["status"] == "refused"
    assert "Exact intervals" in refused["items"][0]["warnings"][0]
    oversized = [{**base, "type": "contact_sheet", "step_ms": 20, "start_ms": 0, "end_ms": 1000,
                  "id": f"sheet_{index}"} for index in range(3)]
    request = local_request(project, tmp_path, "too_many_frames", oversized, detail="exact")
    failed = subprocess.run([sys.executable, "-m", "cutonaut", "-p", str(project.root), "--json",
                             "evidence", str(request), "--allow-media"], capture_output=True, encoding="utf-8")
    assert failed.returncode != 0
    assert json.loads(failed.stdout)["errors"][0]["code"] == "EVIDENCE_LIMIT"

def test_frame_uses_exact_pts_well_into_long_source(tmp_path):
    source = tmp_path / "long-clock.mkv"
    ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=0.2",
            "-vf", "setpts='if(eq(N,0),0,PTS+5400/TB)'", "-fps_mode", "passthrough",
            "-c:v", "libx264", "-g", "1", source])
    project = Project.init(tmp_path / "long-clock-project")
    project.register(source, media_id="test")
    item = {"source_id": "test", "type": "frame", "id": "late",
            "start_ms": 5400041, "end_ms": 5400090}
    request = local_request(project, tmp_path, "late", [item], detail="exact")
    out = cli(project, "evidence", request, "--allow-media")
    response = json.loads(Path(out["response_file"]).read_text(encoding="utf-8"))
    row = response["items"][0]
    assert row["status"] == "ready"
    assert row["metadata"]["frame"]["decoded_source_time_ms"] == "5400080"


def test_transcript_comparison_batch_preserves_baseline(tmp_path, monkeypatch):
    from cutonaut import analysis, local_evidence
    from cutonaut.common import read_json
    from cutonaut.exchange import evidence

    project = multistream(tmp_path)
    models = [tmp_path / name for name in ("tiny", "small")]
    for model in models:
        model.mkdir()
        for name in ("model.bin", "config.json", "tokenizer.json"):
            (model / name).write_bytes(model.name.encode())
    monkeypatch.setattr(analysis.importlib.metadata, "version", lambda _: "fixture")
    loaded, decoded = [], []

    class Backend:
        fallback_reason = None
        device = "cpu"
        compute_type = "int8"

        def __init__(self, model, device, language, prompt):
            self.baseline = model.name == "tiny"
            loaded.append((model.name, device, language, prompt))

        def transcribe(self, pcm):
            decoded.append(len(pcm))
            assert np.std(pcm) > .05
            text = "green" if self.baseline else "blue"
            return [{"text": text, "start": .1, "end": .6,
                     "words": [{"word": text, "start": .1, "end": .6,
                                "probability": .2 if self.baseline else .9}],
                     "avg_logprob": -1.5 if self.baseline else -.2,
                     "no_speech_prob": .1}], "en"

        def close(self):
            pass

    monkeypatch.setattr(analysis, "Transcriber", Backend)
    monkeypatch.setattr(local_evidence, "Transcriber", Backend)
    global_result = analysis.analyze(project, streams=[2], model=models[0], device="cpu", language="en")
    revision = global_result["analysis_id"]
    manifest = project.root / "cache" / "analysis" / "manifests" / f"{revision}.json"
    saved = file_hash(manifest)
    item = {"source_id": "test", "type": "transcript_comparison", "id": "early",
            "stream_index": 2, "start_ms": 0, "end_ms": 1000}
    items = [item, {**item, "id": "late", "start_ms": 2000, "end_ms": 3000},
             {**item, "id": "wrong_stream", "stream_index": 3}]
    request = read_json(local_request(project, tmp_path, "adaptive", items,
                                      analysis_id=revision, detail="exact"))
    options = dict(model=models[1], language="en", device="cpu", prompt="Blue")
    result = evidence(project, request, **options)
    assert [row["status"] for row in result["response"]["items"]] == ["ready", "ready", "refused"]
    result_dir = Path(result["package"])
    reading = read_json(result_dir / "early.json")
    assert reading["baseline"]["rows"][0]["text"] == "green"
    assert reading["baseline"]["rows"][0]["asr_review_flags"] == ["low_word_probability", "low_segment_logprob"]
    assert reading["alternative"]["rows"][0]["text"] == "blue"
    assert reading["comparison"]["token_similarity"] == 0
    assert reading["alternative"]["asr"]["vocabulary_hint_used"]
    later = read_json(result_dir / "late.json")
    assert later["baseline"]["rows"] == [] and later["alternative"]["rows"][0]["start_ms"] == 2100
    assert loaded == [("tiny", "cpu", "en", None), ("small", "cpu", "en", "Blue")]
    assert decoded == [160000, 16000, 16000]
    repeated = evidence(project, {**request, "request_id": "reuse"}, **options)
    assert repeated["cache"]["asr"] == {"hits": 2, "misses": 0}
    assert len(loaded) == 2
    changed = evidence(project, {**request, "request_id": "changed"}, **{**options, "prompt": "Green"})
    assert changed["cache"]["asr"] == {"hits": 0, "misses": 2}
    assert len(loaded) == 3 and file_hash(manifest) == saved
    assert file_hash(result_dir / "early.json") == file_hash(Path(repeated["package"]) / "early.json")


def test_audio_event_review_uses_decoded_signal_and_cache(tmp_path):
    source = tmp_path / "acoustic-changes.wav"
    ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=0.5",
            "-f", "lavfi", "-i", "aevalsrc=0.04*sin(2*PI*200*t):s=16000:d=1",
            "-f", "lavfi", "-i", "aevalsrc=0.99999*sin(2*PI*200*t):s=16000:d=0.5",
            "-f", "lavfi", "-i", "aevalsrc=0.4*sin(2*PI*4000*t):s=16000:d=1",
            "-filter_complex", "[0:a][1:a][2:a][3:a]concat=n=4:v=0:a=1[a]",
            "-map", "[a]", "-c:a", "pcm_f32le", source])
    project = Project.init(tmp_path / "project")
    project.register(source, media_id="test")
    baseline = cli(project, "analyze", "--skip-asr")
    overview = json.loads(Path(cli(project, "export", baseline["analysis_id"])["overview_file"]).read_text())
    bins = overview["sources"][0]["intervals"]
    assert sum(row["audio"]["0"]["level_changes"] for row in bins) >= 2
    assert sum(row["audio"]["0"]["near_full_scale_windows"] for row in bins) == 2

    item = {"source_id": "test", "type": "audio_events", "id": "cues",
            "stream_index": 0, "start_ms": 0, "end_ms": 3000}
    out = cli(project, "evidence", local_request(project, tmp_path, "audio_cues", [item]))
    rows = json.loads((Path(out["package"]) / "cues.json").read_text())
    assert {row["type"] for row in rows} == {
        "quiet_span", "level_change", "near_full_scale", "spectral_balance_change"}
    assert (rows[0]["start_ms"], rows[0]["end_ms"]) == (0, 500)
    jump = next(row for row in rows if row.get("timestamp_ms") == 1500)
    assert jump["type"] == "level_change" and jump["delta_db"] > 25
    spectrum = next(row for row in rows if row["type"] == "spectral_balance_change")
    assert spectrum["timestamp_ms"] == 2000 and spectrum["distance"] > .9
    assert spectrum["before_energy_share"][0] > .95 and spectrum["after_energy_share"][-1] > .95
    again = cli(project, "evidence", local_request(project, tmp_path, "same_cues", [item]))
    assert again["cache"] == {"audio": {"hits": 1, "misses": 0}}
    exact = cli(project, "evidence", local_request(project, tmp_path, "exact_cues", [item],
                                                   detail="exact", analysis_id=baseline["analysis_id"]))
    metadata = json.loads(Path(exact["response_file"]).read_text())["items"][0]["metadata"]
    assert metadata["window_ms"] == 20 and metadata["minimum_quiet_ms"] == 80
    assert not metadata["baseline_asr_used"]


def test_visual_metrics_and_adaptive_sheet_from_decoded_frames(tmp_path):
    source = tmp_path / "activity.mkv"
    ffmpeg(["-f", "lavfi", "-i", "color=black:s=160x90:r=20:d=1",
            "-f", "lavfi", "-i", "color=white:s=160x90:r=20:d=1",
            "-f", "lavfi", "-i", "testsrc2=s=160x90:r=20:d=2",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "ffv1", source])
    project = Project.init(tmp_path / "project")
    project.register(source, media_id="test")
    baseline = cli(project, "analyze", "--skip-asr", "--visual-review")
    assert baseline["cache"]["visual"] == {"hits": 0, "misses": 2}
    assert cli(project, "analyze", "--skip-asr", "--visual-review")["cache"]["visual"]["hits"] == 2
    exported = cli(project, "export", baseline["analysis_id"], "--allow-media")
    overview = json.loads(Path(exported["overview_file"]).read_text())
    record = overview["sources"][0]
    assert sum(row["visual"]["black_samples"] for row in record["intervals"]) == 4
    assert sum(row["visual"]["active_pairs"] for row in record["intervals"]) >= 2
    assert len(record["representatives"]) <= 12
    assert any(row["timestamp_ms"] == 1000 for row in record["representatives"])

    metrics = {"source_id": "test", "type": "visual_metrics", "id": "luma",
               "video_stream_index": 0, "start_ms": 0, "end_ms": 4000, "representatives": 8}
    sheet = {key: value for key, value in metrics.items() if key != "representatives"}
    sheet.update(type="adaptive_contact_sheet", id="sheet", max_frames=8)
    request = local_request(project, tmp_path, "adaptive_frames", [metrics, sheet])
    out = cli(project, "evidence", request, "--allow-media")
    assert out["cache"]["visual"] == {"hits": 2, "misses": 0}
    package = Path(out["package"])
    doc = json.loads((package / "luma.json").read_text())
    assert len(doc["samples"]) == 16
    assert {row["type"] for row in doc["events"]} == {
        "black_sample_run", "repeated_sample_run", "static_sample_run"}
    assert doc["samples"][4]["luma_difference"] > .8
    assert any(row["luma_difference"] > .005 for row in doc["samples"][9:])
    cells = json.loads((package / "sheet-index.json").read_text())
    assert any(row["decoded_source_ms"] == 1000 and row["reason"] == "luma_change" for row in cells)
    with Image.open(package / "sheet.jpg") as image:
        assert image.size == (1000, 304)
        for row in cells:
            x, y = row["cell"] % 5 * 200, row["cell"] // 5 * 152
            value = np.asarray(image.crop((x + 20, y + 20, x + 180, y + 100))).mean()
            if row["decoded_source_ms"] < 1000:
                assert value < 5
            elif row["decoded_source_ms"] < 2000:
                assert value > 245
    exact = cli(project, "evidence", local_request(project, tmp_path, "luma_exact",
        [{**metrics, "start_ms": 751, "end_ms": 1100}], detail="exact"))
    doc = json.loads((Path(exact["package"]) / "luma.json").read_text())
    assert [row["timestamp_ms"] for row in doc["samples"]] == list(range(800, 1100, 50))


def test_event_cards_refine_context_with_versioned_public_workflow(tmp_path):
    project = multistream(tmp_path)
    items = [
        {"id": "cue", "type": "audio_events", "source_id": "test", "stream_index": 2,
         "start_ms": 1000, "end_ms": 2500},
        {"id": "refused", "type": "frame", "source_id": "test", "start_ms": 1000, "end_ms": 2500},
    ]
    evidence_bundle = cli(project, "evidence", local_request(project, tmp_path, "evidence_cards", items))
    evidence_file = Path(evidence_bundle["package"]) / "cue.json"
    immutable = file_hash(evidence_file)
    assert cli(project, "event-card", "list")["items"] == []
    example = cli(project, "examples", "event-card")
    assert cli(project, "schema", "event-card")["properties"]["time_space"]["const"] == "SOURCE"

    first = {"kind": "event_card", "protocol_version": "1.2", "project_id": project.id,
             "card_id": "setup", "source_id": "test", "time_space": "SOURCE",
             "start_ms": 1000, "end_ms": 1500, "title": "Setup"}

    def document(card):
        path = tmp_path / "card.json"
        path.write_text(json.dumps(card), encoding="utf-8")
        return path

    assert cli(project, "event-card", "save", document(first))["revision"] == 1
    reveal = {**first, "card_id": "event", "start_ms": 1500, "end_ms": 1900, "title": "Event",
              "links": [{"card_id": "setup", "relation": "result_of", "uncertainty": "medium"}]}
    reaction = {**example, **first, "card_id": "reaction", "start_ms": 1900, "end_ms": 2300,
                "title": "Possible reaction", "evidence": [{"request_id": "evidence_cards", "item_id": "cue"}],
                "links": [{"card_id": "event", "relation": "response_to", "uncertainty": "high"}]}
    reaction.pop("ok", None)
    conclusion = {**first, "card_id": "conclusion", "start_ms": 2300, "end_ms": 3000, "title": "Conclusion",
                  "links": [{"card_id": "reaction", "relation": "result_of", "uncertainty": "unknown"}]}
    for card in (reveal, reaction, conclusion):
        assert cli(project, "event-card", "save", document(card))["revision"] == 1
    full = cli(project, "event-card", "get", "reaction", "--full")
    assert full["annotations"][0]["kind"] == "reaction"
    assert full["evidence"] == reaction["evidence"]
    assert full["links"][0]["uncertainty"] == "high"

    page = cli(project, "event-card", "list", "--source", "test", "--start-ms", 1500, "--end-ms", 2300,
               "--limit", 1, "--fields", "card_id,revision")
    assert page["items"] == [{"card_id": "event", "revision": 1}]
    next_page = cli(project, "event-card", "list", "--source", "test", "--start-ms", 1500, "--end-ms", 2300,
                    "--offset", page["page"]["next_offset"])
    assert [row["card_id"] for row in next_page["items"]] == ["reaction"]
    assert next_page["items"][0]["evidence_count"] == 1
    revised = {**reaction, "title": "Reaction for review", "revision": 1}
    assert cli(project, "event-card", "save", document(revised))["revision"] == 2

    def rejected(card, code, status=2):
        result = subprocess.run([sys.executable, "-m", "cutonaut", "--project", str(project.root),
                                 "--json", "event-card", "save", str(document(card))],
                                capture_output=True, encoding="utf-8")
        assert result.returncode == status
        assert json.loads(result.stdout)["errors"][0]["code"] == code

    rejected(revised, "CARD_REVISION_CONFLICT", 4)
    latest = {**revised, "revision": 2}
    rejected({**latest, "end_ms": 10001}, "CARD_RANGE")
    rejected({**latest, "evidence": [{"request_id": "evidence_cards", "item_id": "refused"}]}, "CARD_EVIDENCE")
    rejected({**latest, "links": [{"card_id": "reaction", "relation": "related_to", "uncertainty": "low"}]},
             "CARD_LINK")
    rejected({**latest, "links": [{"card_id": "unknown", "relation": "precedes", "uncertainty": "low"}]},
             "CARD_NOT_FOUND")
    assert cli(project, "event-card", "get", "reaction", "--fields", "revision,title") == {
        "ok": True, "revision": 2, "title": "Reaction for review"}
    assert file_hash(evidence_file) == immutable
    assert not list((project.root / "cache" / "analysis" / "manifests").glob("*.json"))
