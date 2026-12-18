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


def test_audio_preflight_measures_individual_streams_and_limiter(edit_project, tmp_path):
    project, _, plan = edit_project
    source = tmp_path / "dynamic.mkv"
    ffmpeg(["-f", "lavfi", "-i", "color=red:s=160x90:r=20:d=6",
            "-f", "lavfi", "-i", r"aevalsrc=(0.10+0.88*between(t\,1.53\,1.535))*sin(2*PI*440*t):s=48000:d=6",
            "-f", "lavfi", "-i", r"aevalsrc=(0.009+0.031*lt(t\,3))*sin(2*PI*660*t):s=48000:d=6",
            "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-c:a", "pcm_f32le", source])
    fingerprint = file_hash(source)
    project.register(source, media_id="dynamic")
    analysis = cli(project, "analyze", "--source", "dynamic", "--skip-asr", "--stream", 1, "--stream", 2)
    plan.update(protocol_version="1.2", plan_id="dynamics", analysis_id=analysis["analysis_id"],
                master_audio={"target_lufs": -18, "true_peak_limit_dbtp": -2, "max_master_gain_db": 12},
                timeline=[{"clip_id": "dialogue", "source_id": "dynamic", "in_ms": 0, "out_ms": 6000,
                           "audio_streams": [1, 2],
                           "stream_gains": [{"stream_index": 1, "gain_db": 6}, {"stream_index": 2, "gain_db": -6}]}])
    file = tmp_path / "dynamic.json"
    write_json(file, plan)
    preserve = cli(project, "audio-preflight", file, "--voice-target-lufs", "-23", "--allow-media")
    before = preserve["audio_metrics"]
    assert before["gain_constraints"] == ["true_peak_headroom"]
    assert before["final_lufs"] < -19
    assert preserve["source_fragment_count"] == 2
    report_path = Path(preserve["report_file"])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    loud, quiet = report["source_fragments"]
    assert (loud["configured_stream_gain_db"], quiet["configured_stream_gain_db"]) == (6, -6)
    assert loud["metrics"]["lufs"] - quiet["metrics"]["lufs"] > 5
    assert loud["metrics"]["true_peak_dbtp"] > quiet["metrics"]["true_peak_dbtp"] + 15
    assert loud["metrics"]["lra"] is not None
    assert quiet["suggested_gain_to_voice_target_db"] > loud["suggested_gain_to_voice_target_db"]
    assert not list((project.root / "cache" / "video").glob("*.mp4"))
    assert not list((project.root / "plans").glob("*.json"))

    plan["master_audio"]["peak_strategy"] = "limit"
    write_json(file, plan)
    limited = cli(project, "audio-preflight", file, "--allow-media")
    after = limited["audio_metrics"]
    assert "limiter_engaged_estimate" in after["gain_constraints"]
    assert abs(after["final_lufs"] + 18) < .6
    assert after["final_true_peak_dbtp"] <= -1.8
    assert after["final_lufs"] > before["final_lufs"] + 2
    output = cli(project, "render", file, "--encoder", "cpu", "--profile")
    performance = output["performance"]
    assert performance["backends"]["video_output_codec"] == ["libx264"]
    assert performance["backends"]["audio_mix"] == ["numpy_cpu"]
    for stage in ("video_render", "audio_mix", "audio_mastering", "loudness_measurement"):
        assert performance["stages"][stage]["wall_s"] > 0
    assert output["report"]["audio_metrics"] == after
    pcm = tmp_path / "gain-check.f32"
    ffmpeg(["-i", Path(limited["report_file"]).parent / "master.m4a", "-f", "f32le", pcm])
    audio = np.fromfile(pcm, dtype="<f4").reshape(-1, 2)
    bins = np.abs(np.fft.rfft(audio[48000:72000, 0]))
    assert bins[220] / bins[330] == pytest.approx((.10 / .04) * 10**(12/20), rel=.12)
    assert file_hash(source) == fingerprint


def test_partial_ducking_matches_full_mix_on_sample_grid(edit_project):
    from cutonaut.audio import mix_audio
    from cutonaut.timeline import compile_plan

    project, _, plan = edit_project
    plan.pop("timeline")
    plan.update(protocol_version="1.2", composition={
        "duration_ms": 2500, "video_tracks": [{"track_id": "picture", "items": [
            {"item_id": "scene", "type": "solid", "color": "#000000", "start_ms": 500, "duration_ms": 1500}]}],
        "audio_tracks": [
            {"track_id": "lead", "bus_id": "speech", "items": [
                {"item_id": "voice", "type": "tone", "waveform": "sine", "frequency_hz": 440, "start_ms": 300, "duration_ms": 1900}]},
            {"track_id": "bed", "bus_id": "music", "items": [
                {"item_id": "ambient", "type": "tone", "waveform": "sine", "frequency_hz": 660, "start_ms": 0, "duration_ms": 2500}]}],
        "audio_buses": [{"bus_id": "speech"}, {"bus_id": "music", "ducking": {
            "trigger_bus_id": "speech", "attenuation_db": -14, "threshold_dbfs": -50,
            "attack_ms": 20, "release_ms": 250}}]})
    tl = compile_plan(project, plan)
    with project.workspace() as first, project.workspace() as second:
        stems = [{"bus_ids": ["music"], "artifact_id": "music"}]
        full, _ = mix_audio(tl, project, Path(first), 0, 120000, stems)
        low, high = 16003, 105407
        clipped, _ = mix_audio(tl, project, Path(second), low, high, stems)
        expected = np.fromfile(full, dtype="<f4").reshape(-1, 2)
        actual = np.fromfile(clipped, dtype="<f4").reshape(-1, 2)
        np.testing.assert_array_equal(actual, expected[low:high])
        music = np.fromfile(Path(first) / "stem-music.f32", dtype="<f4").reshape(-1, 2)
        assert np.std(music[45000:48000]) < .3 * np.std(music[4800:7800])
        assert np.std(expected[17000:22000] - music[17000:22000]) > .005  # J-cut before video
        assert np.std(expected[99000:104000] - music[99000:104000]) > .005  # L-cut after video


def test_dense_evidence_matches_independent_vfr_seeks_and_shares_pcm(tmp_path):
    from cutonaut.analysis_cache import Checkpoints
    from cutonaut.local_evidence import frame_at, frame_key

    source = tmp_path / "variable.mkv"
    ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=320x180:r=30000/1001:d=4",
            "-f", "lavfi", "-i", "sine=f=430:r=48000:d=4",
            "-vf", r"select=not(eq(mod(n\,7)\,3))", "-fps_mode", "passthrough",
            "-c:v", "libx264", "-c:a", "pcm_s16le", source])
    project = Project.init(tmp_path / "dense-project")
    project.register(source, media_id="test")
    entry = project.resource("test", ("source",))
    start, end, step = 71, 370, 20
    interval = {"source_id": "test", "start_ms": start, "end_ms": end}
    doc = {"kind": "evidence_request", "protocol_version": "1.2", "project_id": project.id,
           "request_id": "cold", "detail": "exact",
           "items": [{**interval, "type": "contact_sheet", "id": "sheet", "step_ms": step},
                     {**interval, "type": "audio_events", "id": "events", "stream_index": 1},
                     {**interval, "type": "audio_metrics", "id": "levels", "stream_index": 1}]}
    file = tmp_path / "dense.json"
    write_json(file, doc)
    cold = cli(project, "evidence", file, "--allow-media", "--profile")
    perf = cold["performance"]
    assert all(item["status"] == "ready" for item in cold["items"]), cold["items"]
    assert perf["stages"]["analysis_audio_decode"]["calls"] == 1
    assert perf["stages"]["ffmpeg"]["calls"] == 3  # frame group, mono PCM and native loudness
    assert perf["backends"]["source_video_decode"] == ["ffmpeg_cpu"]
    assert perf["memory"]["python_peak_rss_bytes"] > 0
    bundle = Path(cold["package"])
    index = json.loads((bundle / "sheet-index.json").read_text(encoding="utf-8"))
    cache = Checkpoints(project, ("frames",))
    manual = tmp_path / "manual.jpg"
    for sample in index:
        stamp = sample["requested_source_ms"]
        expected = cache.image_path(frame_key(entry, 0, stamp, end, 200, 130)).read_bytes()
        row = frame_at(cache, entry, 0, stamp, end, manual, width=200, height=130)
        assert row["decoded_source_time_ms"] == sample["decoded_source_time_ms"]
        assert manual.read_bytes() == expected
    assert len({row["decoded_source_ms"] for row in index}) < len(index)  # some targets share a VFR frame

    write_json(file, {**doc, "request_id": "warm"})
    warm = cli(project, "evidence", file, "--allow-media", "--profile")
    assert "ffmpeg" not in warm["performance"]["stages"]
    assert file_hash(Path(warm["package"]) / "sheet.jpg") == file_hash(bundle / "sheet.jpg")


def test_packaged_editing_topics_and_sound_bridge(edit_project, tmp_path):
    project, source, baseline = edit_project
    index = cli(project, "guide", "topics")
    assert [row["id"] for row in index["topics"]] == ["story", "picture", "text", "sound", "review"]
    for row in index["topics"]:
        for language in ("en", "ru"):
            result = cli(project, "guide", "topics", row["id"], "--language", language)
            assert result["topic"] == row["id"] and result["language"] == language
            assert result["guide"].startswith("# ")
    example = cli(project, "examples", "sound-bridge")
    example.pop("ok", None)
    example.update(project_id=project.id, analysis_id=baseline["analysis_id"])
    composition = example["composition"]
    for track in composition["video_tracks"] + composition["audio_tracks"]:
        for item in track["items"]:
            if "source_id" in item:
                item["source_id"] = "test"
    composition["audio_tracks"][1]["items"][0]["stream_index"] = 2
    path = tmp_path / "bridge.json"
    write_json(path, example)
    cli(project, "validate", path)
    request = tmp_path / "bridge-evidence.json"
    write_json(request, {"kind": "evidence_request", "protocol_version": "1.2",
                         "project_id": project.id, "plan_id": example["plan_id"], "request_id": "bridge",
                         "items": [{"id": "bridge", "type": "output_review", "start_ms": 0, "end_ms": 2000}]})
    before = file_hash(source)
    result = cli(project, "evidence", request, "--plan", path, "--allow-media")
    mix = Path(result["package"]) / "bridge-mix.wav"
    pcm = tmp_path / "bridge.f32"
    ffmpeg(["-i", mix, "-f", "f32le", pcm])
    audio = np.fromfile(pcm, dtype="<f4").reshape(-1, 2)
    assert len(audio) == 96000

    def amplitude(frequency, start, end):
        samples = audio[start:end, 0]
        carrier = np.exp(-2j * np.pi * frequency * np.arange(len(samples)) / 48000)
        return abs(samples @ carrier) / len(samples)

    assert amplitude(660, 24000, 28800) < 1e-4
    assert amplitude(660, 38400, 43200) > .005  # J-cut before picture changes
    assert amplitude(440, 50400, 55200) > .05  # L-cut after picture changes
    assert amplitude(440, 62400, 67200) < 1e-4
    assert file_hash(source) == before

def test_catalog_sequence_mix_example_validates(edit_project, tmp_path):
    project, _, baseline = edit_project
    example = cli(project, "examples", "sequence-mix")
    example.pop("ok", None)
    example.update(project_id=project.id, analysis_id=baseline["analysis_id"])
    path = tmp_path / "sequence-mix.json"
    write_json(path, example)
    result = cli(project, "validate", path)
    assert result["frames"] == 20
    assert result["samples"] == 48000
