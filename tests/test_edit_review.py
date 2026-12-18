"""Decoded OUTPUT review, variant and preflight fixtures."""

import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from cutonaut.common import file_hash, write_json
from cutonaut.media import ffmpeg
from cutonaut.project import Project
from test_investigation import cli


@pytest.fixture
def edit_project(tmp_path):
    source = tmp_path / "source.mkv"
    ffmpeg(["-f", "lavfi", "-i", "color=red:s=160x90:r=20:d=2",
            "-f", "lavfi", "-i", "color=black:s=160x90:r=20:d=2",
            "-f", "lavfi", "-i", "aevalsrc=0.4*sin(2*PI*440*t)*lt(t\\,2):s=48000:d=4",
            "-f", "lavfi", "-i", "aevalsrc=0.04*sin(2*PI*660*t):s=48000:d=4",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a", "-map", "3:a", "-c:v", "libx264",
            "-c:a", "pcm_f32le", source])
    project = Project.init(tmp_path / "project", "test")
    project.register(source, media_id="test")
    analysis = cli(project, "analyze", "--skip-asr", "--stream", 1, "--stream", 2)
    plan = {"kind": "edit_plan", "protocol_version": "1.0", "project_id": project.id,
            "analysis_id": analysis["analysis_id"], "plan_id": "draft",
            "output": {"width": 320, "height": 320, "fps_num": 20},
            "timeline": [{"clip_id": tag, "source_id": "test", "in_ms": a, "out_ms": b,
                          "audio_streams": [1]}
                         for tag, a, b in [("first", 0, 1000), ("blank", 2000, 3400), ("repeat", 0, 600)]]}
    return project, source, plan


def test_output_evidence_and_cut_batch(edit_project, tmp_path):
    project, source, plan = edit_project
    original = file_hash(source)
    root = project.root / "cache" / "analysis"
    manifest = root / "manifests" / (plan["analysis_id"] + ".json")
    state = project.analysis(plan["analysis_id"])
    # Inject deterministic estimated word timing to exercise projection independently of the ASR model.
    audio = root / "asr" / "review-fixture.json"
    write_json(audio, {"rows": [{"start_ms": 850, "end_ms": 1120, "text": "two words", "words": [
        {"start_ms": 850, "end_ms": 940, "text": "two"}, {"start_ms": 940, "end_ms": 1120, "text": " words"}]}]})
    state["chunks"]["test"][0]["transcripts"]["1"] = audio.relative_to(root).as_posix()
    write_json(manifest, state)
    for name, lo, hi, links in [
        ("event", 2100, 2200, []),
        ("setup", 1100, 1300, [{"card_id": "event", "relation": "context_for", "uncertainty": "medium"}]),
    ]:
        card = tmp_path / f"{name}.json"
        write_json(card, {"kind": "event_card", "protocol_version": "1.2", "project_id": project.id,
                          "card_id": name, "title": name, "source_id": "test", "time_space": "SOURCE",
                          "start_ms": lo, "end_ms": hi, "links": links})
        cli(project, "event-card", "save", card)

    plan_file = tmp_path / "draft.json"
    request = tmp_path / "request.json"
    write_json(plan_file, plan)
    write_json(request, {"kind": "evidence_request", "protocol_version": "1.2", "project_id": project.id,
                         "plan_id": "draft", "request_id": "inspection", "detail": "exact",
                         "items": [{"id": "join", "type": "output_review", "start_ms": 0, "end_ms": 3000,
                                    "card_ids": ["event"]}]})
    result = cli(project, "evidence", request, "--plan", plan_file, "--allow-media")
    item, = result["items"]
    assert item["status"] == "ready", item
    assert {"BLACK_FRAMES", "LONG_QUIET_SPAN", "ABRUPT_AUDIO", "POSSIBLE_CUT_WORD",
            "POSSIBLE_CUT_UTTERANCE", "REUSED_SOURCE", "CONTEXT_COVERAGE"} <= item["warning_counts"].keys()
    bundle = Path(result["package"])
    details = json.loads((bundle / "join-timeline.json").read_text(encoding="utf-8"))
    assert [cut["frame"] for cut in details["cuts"]] == [20, 48]
    assert [(row["output_start_ms"], row["source_start_ms"]) for row in details["mapping"][:3]] == [
        (0, 0), (1000, 2000), (2400, 0)]
    assert details["transcript"][0]["words"][-1]["output_end_ms"] == 1000
    assert [(r["card_id"], r["audio_coverage"], r["video_coverage"]) for r in details["cards"]] == [
        ("event", 1, 1), ("setup", 0, 0)]
    assert Image.open(bundle / "join-frame-1.png").getpixel((160, 160)) == (0, 0, 0)
    pcm = tmp_path / "decoded.f32"
    ffmpeg(["-i", bundle / "join-mix.wav", "-f", "f32le", pcm])
    audio = np.fromfile(pcm, dtype="<f4").reshape(-1, 2)
    assert len(audio) == 144000
    assert np.abs(audio[:48000]).max() > .2
    assert np.abs(audio[48000:115200]).max() < 1e-5
    batch = cli(project, "review-cuts", plan_file, "--count", 1, "--offset", 1)
    assert batch["page"] == {"total": 2, "offset": 1, "next_offset": None}
    assert [item["id"] for item in batch["items"]] == ["cut-48"]
    assert batch["items"][0]["files"] == ["cut-48-timeline.json"]
    assert not list((project.root / "plans").iterdir())
    assert file_hash(source) == original


def test_preview_comparison_reuses_cache_and_keeps_plan_experiments_isolated(edit_project, tmp_path):
    from copy import deepcopy

    from cutonaut.media import probe

    project, source, plan = edit_project
    plan_b, plan_c = deepcopy(plan), deepcopy(plan)
    plan_b["plan_id"], plan_c["plan_id"] = "quiet", "shorter"
    plan_b["timeline"][0]["audio_effects"] = [
        {"command_id": "balance", "type": "gain", "start_ms": 0, "end_ms": 1000, "db": -6}]
    plan_c["timeline"][0].update(out_ms=900, speed=1.5, video_effects=[
        {"command_id": "grade", "type": "color", "start_ms": 0, "end_ms": 600, "saturation": 0},
        {"command_id": "title", "type": "caption", "start_ms": 0, "end_ms": 600, "text": "Variant"}])
    plan_c["timeline"][1]["transition_in"] = {"type": "crossfade", "duration_ms": 100}
    files = [tmp_path / f"{entry['plan_id']}.json" for entry in (plan, plan_b, plan_c)]
    for path, entry in zip(files, (plan, plan_b, plan_c)):
        write_json(path, entry)
    checksums = [file_hash(path) for path in [source, *files]]
    cli(project, "compile", files[0])
    saved = project.root / "plans" / "draft.json"
    revision = file_hash(saved)

    audio = cli(project, "preview-batch", *files, "--audio-only", "--end-ms", 1800)
    assert not list((project.root / "cache" / "video").glob("*.mp4"))
    assert audio["variants"][1]["cache"] == {"audio_hits": 2, "audio_built": 0}
    waves = []
    for row in audio["variants"]:
        artifact = Path(audio["package"]) / row["file"]
        assert probe(artifact)["streams"][0]["codec_name"] == "pcm_f32le"
        pcm = tmp_path / f"{row['plan_id']}.f32"
        ffmpeg(["-i", artifact, "-f", "f32le", pcm])
        waves.append(np.fromfile(pcm, dtype="<f4").reshape(-1, 2))
    assert all(len(wave) == 86400 for wave in waves)
    np.testing.assert_allclose(waves[1][480:47520], waves[0][480:47520] * 10**(-6/20), atol=1e-6)
    assert np.abs(waves[2][30000:48000]).max() < .001

    video = cli(project, "preview-batch", *files, "--end-ms", 1800)
    assert video["variants"][1]["cache"]["video_built"] == 0
    assert video["variants"][1]["cache"]["video_hits"] == 2
    for row, colored in zip(video["variants"], [True, True, False]):
        artifact = Path(video["package"]) / row["file"]
        image = tmp_path / f"{row['plan_id']}.png"
        ffmpeg(["-ss", "0.2", "-i", artifact, "-frames:v", "1", "-threads", "1", image])
        r, g, b = Image.open(image).getpixel((150, 100))
        assert (r > max(g, b) + 60) if colored else (max(r, g, b) - min(r, g, b) < 10)
        assert int(probe(artifact)["streams"][0]["nb_frames"]) == 36
    assert [path.name for path in saved.parent.glob("*.json")] == ["draft.json"]
    assert file_hash(saved) == revision
    assert [file_hash(path) for path in [source, *files]] == checksums
