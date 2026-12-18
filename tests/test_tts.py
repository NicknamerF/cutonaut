from dataclasses import replace
import json
import os
from pathlib import Path

import pytest

from cutonaut import tts
from cutonaut.cli import main
from cutonaut.common import CutonautError, file_hash, write_json
from cutonaut.media import ffmpeg
from cutonaut.project import Project
from test_investigation import cli


@pytest.fixture
def local_voice(tmp_path, monkeypatch):
    weights = tmp_path / "weights"
    weights.write_bytes(b"synthetic stand-in")
    voice = replace(tts.VOICES[tts.DEFAULT_VOICE], sha256=file_hash(weights).removeprefix("sha256:"))
    monkeypatch.setitem(tts.VOICES, voice.name, voice)
    monkeypatch.setenv("CUTONAUT_TTS_MODEL_DIR", str(tmp_path / "models"))
    return voice, weights.read_bytes()


def test_prepare_requires_opt_in_and_verifies_weights(local_voice, monkeypatch):
    voice, contents = local_voice
    requests = []

    def fixture_download(url, target, _limit):
        requests.append(url)
        target.write_bytes(contents if target.suffix == ".onnx" else b"fixture")

    monkeypatch.setattr(tts, "download", fixture_download)
    with pytest.raises(CutonautError, match="allow-download"):
        tts.prepare_voice(voice.name)
    assert requests == []
    target = tts.prepare_voice(voice.name, True)
    assert len(requests) == 3 and all(voice.revision in url for url in requests)
    assert tts.prepare_voice(voice.name) == target
    assert len(requests) == 3
    (target / voice.files[0]).write_bytes(b"broken")
    with pytest.raises(CutonautError, match="SHA-256"):
        tts.prepare_voice(voice.name)


def test_tts_asset_cache_and_cep_placement(tmp_path, local_voice, monkeypatch, capsys):
    voice, weights = local_voice
    target = tts.voice_dir(voice)
    target.mkdir(parents=True)
    for name in voice.files:
        (target / name).write_bytes(weights if name.endswith(".onnx") else b"fixture")
    monkeypatch.setattr(tts, "runtime_version", lambda: "test")
    calls = []

    def synth_fixture(text, _model, _config, wav, settings):
        calls.append((text, settings))
        ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=22050:duration=1", wav])
        return tts.validate_wav(wav)

    monkeypatch.setattr(tts, "synthesize_file", synth_fixture)
    project = Project.init(tmp_path / "project", "test")
    source = tmp_path / "source.mp4"
    ffmpeg(["-f", "lavfi", "-i", "color=c=blue:s=320x320:r=20:d=1", "-c:v", "libx264", source])
    project.register(source, media_id="test")
    analysis = cli(project, "analyze", "--skip-asr")
    original = file_hash(source)
    with pytest.raises(CutonautError, match="uses language"):
        tts.synthesize(project, "Привет!", voice.name, "nl")
    with pytest.raises(CutonautError, match="volume"):
        tts.synthesize(project, "Привет!", voice.name, "ru", volume=float("nan"))
    assert main(["-p", str(project.root), "--json", "tts", "synth", "--voice", voice.name,
                 "--language", "ru", "--text", "Привет!"]) == 0
    first = json.loads(capsys.readouterr().out)
    again = tts.synthesize(project, "Привет!", voice.name, "ru")
    changed = tts.synthesize(project, "Привет!", voice.name, "ru", length_scale=1.2)
    assert len(calls) == 2 and calls[0][0] == "Привет!"
    assert not first["cache_hit"] and again["cache_hit"]
    assert first["asset_id"] == again["asset_id"] != changed["asset_id"]
    assert first["duration_ms"] == 1000 and first["stream_index"] == 0
    assert tts.validate_wav(Path(first["file"])) == 22050
    path = tmp_path / "plan.json"
    write_json(path, {"kind": "edit_plan", "protocol_version": "1.0", "project_id": project.id,
                      "analysis_id": analysis["analysis_id"], "plan_id": "voice",
                      "output": {"width": 320, "height": 320, "fps_num": 20},
                      "timeline": [{"clip_id": "base", "source_id": "test", "in_ms": 0, "out_ms": 1000}],
                      "audio_bed": [{"clip_id": "voice", "asset_id": first["asset_id"],
                                     "in_ms": 0, "out_ms": 1000, "start_ms": 0}]})
    assert cli(project, "validate", path)["duration_ms"] == 1000
    assert file_hash(source) == original
    assert not list((project.root / "generated_audio").glob("*.txt"))


@pytest.mark.skipif(not os.environ.get("CUTONAUT_TEST_TTS"), reason="requires prepared local Piper and Denis weights")
def test_real_piper_russian_offline(tmp_path, monkeypatch):
    def prohibit_network(*_args):
        pytest.fail("unexpected model download")

    monkeypatch.setattr(tts, "download", prohibit_network)
    assert tts.tts_doctor(tts.DEFAULT_VOICE, test=True)["status"] == "ready"
    project = Project.init(tmp_path / "project", "russian")
    text = "В четверг в семь часов начнётся новый выпуск. Проверьте звук перед монтажом."
    result = tts.synthesize(project, text, tts.DEFAULT_VOICE, "ru", length_scale=1.05)
    assert result["device"] == "cpu" and result["duration_ms"] > 1500
    assert tts.validate_wav(Path(result["file"])) > 33075
    assert tts.synthesize(project, text, tts.DEFAULT_VOICE, "ru", length_scale=1.05)["cache_hit"]
