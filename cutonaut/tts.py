"""Optional local Piper synthesis. Generated WAVs are immutable project assets."""
from dataclasses import dataclass
import math
import os
from pathlib import Path
import sys
import tempfile
from urllib.error import URLError
from urllib.request import urlopen
import wave

from .common import CutonautError, digest, file_hash, publication
from .media import run
from .performance import measured


@dataclass(frozen=True)
class Voice:
    language: str
    locale: str
    speaker: str
    revision: str
    sha256: str

    @property
    def name(self):
        return f"{self.locale}-{self.speaker}-medium"

    @property
    def url(self):
        return (f"https://huggingface.co/rhasspy/piper-voices/resolve/{self.revision}/"
                f"{self.language}/{self.locale}/{self.speaker}/medium")

    @property
    def files(self):
        return (f"{self.name}.onnx", f"{self.name}.onnx.json", "MODEL_CARD")


VOICES = {voice.name: voice for voice in (
    Voice("ru", "ru_RU", "denis", "cf910fb59f1d79ab3b625a63993a108751c6c25d",
          "879bc365cb14d1380e3f5ed6044162ccf54c99f6161871569b7f830aec3ce841"),
    Voice("nl", "nl_BE", "rdh", "e7229f7d33a10e145e109b886d661984201ac3c4",
          "59fcf2d6037e1c12386e3d2cf6721c727f286cfeec9db5617407d3bfb4c32559"),
)}
DEFAULT_VOICE = next(iter(VOICES))
PARAMETERS = {
    "length_scale": (.5, 2, None),
    "noise_scale": (0, 1, None),
    "noise_w_scale": (0, 1, None),
    "sentence_silence": (0, 2, .12),
    "volume": (0.01, 1, 1),
}
MAX_TEXT = 5000


def cache_root():
    override = os.environ.get("CUTONAUT_TTS_MODEL_DIR")
    return (Path(override) if override else Path.home() / ".cache" / "cutonaut" / "tts").resolve()


def voice_dir(voice):
    return cache_root() / f"{voice.name}-{voice.revision}"


def voice_installed(voice):
    return all((voice_dir(voice) / name).is_file() for name in voice.files)


def list_voices():
    return {"backend": "piper", "voices": [
        {"id": voice.name, "language": voice.language, "locale": voice.locale, "sample_rate_hz": 22050,
         "prepared": voice_installed(voice), "dataset_license": "CC0-1.0", "model_card": f"{voice.url}/MODEL_CARD"}
        for voice in VOICES.values()
    ]}


def verify_voice(voice, directory):
    model, config, card = (directory / name for name in voice.files)
    if not all(path.is_file() for path in (model, config, card)):
        raise CutonautError("TTS_MODEL_MISSING", f"Run tts prepare {voice.name} --allow-download", exit_code=3)
    if file_hash(model) != "sha256:" + voice.sha256:
        raise CutonautError("TTS_MODEL_CHECKSUM", "Voice weights failed SHA-256 verification", exit_code=3)
    return model, config


def download(url, target, limit):
    with urlopen(url, timeout=60) as response, target.open("xb") as file:
        total = 0
        while chunk := response.read(1024 * 1024):
            total += len(chunk)
            if total > limit:
                raise CutonautError("TTS_DOWNLOAD", "Voice download exceeded the file size limit", exit_code=3)
            file.write(chunk)


def prepare_voice(voice_id, allow_download=False):
    voice = VOICES[voice_id]
    target = voice_dir(voice)
    if target.exists() or not allow_download:
        verify_voice(voice, target)
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="voice-", dir=target.parent) as temp:
        staging = Path(temp) / "snapshot"
        staging.mkdir()
        try:
            for name in voice.files:
                download(f"{voice.url}/{name}", staging / name, 80 * 1024**2 if name.endswith(".onnx") else 128 * 1024)
        except (URLError, TimeoutError) as error:
            raise CutonautError("TTS_DOWNLOAD", f"Voice download failed: {error.reason if isinstance(error, URLError) else error}",
                                exit_code=3) from error
        verify_voice(voice, staging)
        try:
            staging.rename(target)
        except OSError:
            # Concurrent preparations may publish the same revision first.
            if not target.is_dir():
                raise
            verify_voice(voice, target)
    return target


def piper_command():
    python = os.environ.get("CUTONAUT_PIPER_PYTHON") or sys.executable
    return python, ["-X", "utf8", "-m", "piper_tts"]


def runtime_version():
    python, args = piper_command()
    code, stdout, stderr = run(python, [*args, "--version"], timeout=30, check=False)
    if code or not stdout.strip().startswith("piper "):
        reason = "module missing" if "No module named piper_tts" in stderr else "runtime probe failed"
        raise CutonautError("TTS_BACKEND_UNAVAILABLE", f"Piper {reason}. Install cutonaut[tts] or set CUTONAUT_PIPER_PYTHON.",
                            exit_code=3)
    return stdout.strip().removeprefix("piper ")


def validate_wav(path):
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != 22050:
                raise ValueError("expected 22,050 Hz mono PCM16")
            frames = 0
            audible = False
            while data := wav.readframes(8192):
                frames += len(data) // 2
                audible |= any(data)
            if frames != wav.getnframes() or not audible:
                raise ValueError("empty, silent or truncated waveform")
            return frames
    except (OSError, EOFError, ValueError, wave.Error) as error:
        raise CutonautError("TTS_OUTPUT", f"Piper did not produce valid speech WAV: {error}", exit_code=3) from error


def read_text(text_file):
    with text_file.open("rb") as source:
        return source.read(4 * MAX_TEXT + 4).decode("utf-8-sig")


@measured("tts_inference")
def synthesize_file(text, model, config, destination, settings):
    python, args = piper_command()
    text_path = destination.with_suffix(".txt")
    text_path.write_text(text, encoding="utf-8")
    try:
        options = [value for key, setting in settings.items() if setting is not None
                   for value in ("--" + key.replace("_", "-"), str(setting))]
        code, _, _ = run(python, [*args, "--model", model, "--config", config,
                                  "--input-file", text_path, "--output-file", destination, *options],
                         cwd=destination.parent, check=False, timeout=300)
    finally:
        text_path.unlink(missing_ok=True)
    if code:
        raise CutonautError("TTS_INFERENCE_FAILED", f"Piper exited with status {code}. Check tts doctor --test.",
                            exit_code=3)
    return validate_wav(destination)


def tts_doctor(voice_id, test=False):
    voice = VOICES[voice_id]
    state = {"backend": "piper", "device": "cpu", "voice": voice_id, "language": voice.language,
             "cache_dir": str(voice_dir(voice)), "status": "untested"}
    try:
        state["backend_version"] = runtime_version()
        model, config = verify_voice(voice, voice_dir(voice))
        if test:
            text = {"ru": "Проверка синтеза речи.", "nl": "Test van spraaksynthese."}[voice.language]
            with tempfile.TemporaryDirectory(prefix="cutonaut-tts-") as work:
                state["probe_frames"] = synthesize_file(text, model, config, Path(work) / "probe.wav", {})
            state["status"] = "ready"
    except CutonautError as error:
        if test:
            raise
        state.update(status="unavailable", diagnostic=error.diagnostic())
    return state


@measured("tts")
def synthesize(project, text, voice_id, language, **overrides):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\x00" in text:
        raise CutonautError("TTS_TEXT", f"Supply 1 to {MAX_TEXT} characters of UTF-8 narration text")
    if voice_id not in VOICES:
        raise CutonautError("TTS_VOICE", "Select a voice ID from tts voices")
    voice = VOICES[voice_id]
    if language != voice.language:
        raise CutonautError("TTS_LANGUAGE", f"{voice_id} uses language {voice.language}")
    if overrides.keys() - PARAMETERS.keys():
        raise CutonautError("TTS_PARAMETER", "Unknown synthesis parameter")
    settings = {}
    for key, (low, high, default) in PARAMETERS.items():
        value = overrides.get(key, default)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high):
            raise CutonautError("TTS_PARAMETER", f"{key} must be between {low} and {high}")
        settings[key] = None if value is None else float(value)
    model, config = verify_voice(voice, voice_dir(voice))
    version = runtime_version()
    key = digest({"version": 1, "backend": "piper", "backend_version": version, "voice": voice.name,
                  "revision": voice.revision, "model": voice.sha256, "config": file_hash(config),
                  "text": text, "settings": settings})
    asset_id = f"tts_{key}"
    with project.lock_at(project.root):
        project.reload()
        root = project.root / "generated_audio"
        path = root / f"{asset_id}.wav"
        cache_hit = asset_id in project.media
        if cache_hit:
            project.checked.pop(asset_id, None)
            entry = project.resource(asset_id, ("audio",))
            if Path(entry["path"]) != path.resolve():
                raise CutonautError("TTS_ASSET_COLLISION", "The generated audio ID is already registered at another path")
            asset = project.public(entry)
        else:
            project.safe_output(path)
            root.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".tts-", dir=root) as work:
                staged = Path(work) / "speech.wav"
                synthesize_file(text, model, config, staged, settings)
                with publication(path, "publish generated WAV to"):
                    staged.replace(path)
            asset = project.register(path, "audio", asset_id, label=f"Piper {voice.name}")
        project.assert_stable()
    return {"asset_id": asset_id, "file": str(path), "cache_hit": cache_hit, "voice": voice_id,
            "language": language, "backend": "piper", "device": "cpu", "backend_version": version,
            "duration_ms": asset["metadata"]["duration_ms"], "stream_index": asset["audio_streams"][0]}
