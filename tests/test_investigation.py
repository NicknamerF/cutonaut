import json
import subprocess
import sys
from pathlib import Path

from cutonaut.media import ffmpeg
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
