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

def local_request(project, tmp_path, name, items):
    path = tmp_path / (name + ".json")
    path.write_text(json.dumps({"kind": "evidence_request", "protocol_version": "1.2",
                                "project_id": project.id, "request_id": name, "items": items}), encoding="utf-8")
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
    assert retry["cache"]["local"] == {"hits": 2, "misses": 0}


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
