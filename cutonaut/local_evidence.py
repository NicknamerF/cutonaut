"""Bounded evidence computed directly from a registered source."""
from fractions import Fraction
from pathlib import Path
import re
import tempfile

from PIL import Image, ImageDraw

from .analysis import (Transcriber, audio_windows, decode_audio, model_key,
                       bind_transcript, transcript_rows)
from .asr_environment import missing_model_files
from .common import CutonautError, write_json
from .media import ffmpeg, media_input, seconds
from .project import stream_of

MAX_LOCAL_MS = 60000
MAX_LOCAL_FRAMES = 120
MAX_LOCAL_BATCH_MS = 300000


SHOWINFO_TIME_BASE = re.compile(r"config in time_base:\s*(\d+/\d+)")
SHOWINFO_PTS = re.compile(r"\bn:\s*\d+\s+pts:\s*(-?\d+)\b")


def presentation_times(log):
    time_base = None
    for line in log.splitlines():
        if "Parsed_showinfo_" not in line:
            continue
        if match := SHOWINFO_TIME_BASE.search(line):
            time_base = Fraction(match[1])
        elif time_base is not None and (match := SHOWINFO_PTS.search(line)):
            yield int(match[1]) * time_base * 1000


def frame_at(cache, entry, stream, start, end, target, width=640, height=360):
    """Select the first decoded presentation timestamp at or after start."""
    def extract(path):
        _, _, stderr = ffmpeg(
            ["-copyts", "-start_at_zero", *media_input(entry["path"], start), "-map", f"0:{stream}",
             "-an", "-vf", f"showinfo,scale={width}:{height}:force_original_aspect_ratio=decrease,setsar=1",
             "-frames:v", "1", "-threads", "1", "-update", "1", path], level="info")
        stamp = next(presentation_times(stderr), None)
        if not path.is_file() or stamp is None or not start <= stamp < end:
            raise CutonautError("EVIDENCE_EMPTY", "No decoded frame in the requested interval")
        with Image.open(path) as image:
            image.load()
        image.save(path, quality=88, comment=str(stamp).encode("ascii"))

    cache.image(["source-frame-v2", entry["fingerprint"], stream, start, end, width, height], target, extract)
    with Image.open(target) as image:
        stamp = Fraction(image.info["comment"].decode("ascii"))
    return {"requested_source_ms": start, "decoded_source_ms": round(stamp),
            "decoded_source_time_ms": str(stamp)}


def frame_artifacts(cache, entry, item, root, filename, samples=None):
    start, end = item["start_ms"], item["end_ms"]
    video = stream_of(entry, "video", item.get("video_stream_index"))["stream_index"]
    if item["type"] == "frame":
        row = frame_at(cache, entry, video, start, end, root / filename)
        return [filename], {"frame": row, "video_stream_index": video}
    stamps = range(start, end, item["step_ms"]) if samples is None else samples
    if len(stamps) > 60:
        raise CutonautError("EVIDENCE_LIMIT", "Contact sheet cannot contain more than 60 frames")
    cols = min(5, len(stamps))
    cell_height = 152 if samples is not None else 130
    sheet = Image.new("RGB", (200 * cols, cell_height * ((len(stamps) + cols - 1) // cols)))
    draw = ImageDraw.Draw(sheet)
    cells = []
    with tempfile.TemporaryDirectory(prefix="sheet-", dir=root.parent) as work:
        thumb = Path(work) / "cell.jpg"
        for cell, sample in enumerate(stamps):
            selection = sample if samples is not None else {"requested_source_ms": sample}
            stamp = selection["requested_source_ms"]
            try:
                row = frame_at(cache, entry, video, stamp, end, thumb, width=200, height=130)
            except CutonautError as error:
                if error.code != "EVIDENCE_EMPTY":
                    raise
                cells.append({"cell": cell, **selection, "decoded_source_ms": None})
                continue
            with Image.open(thumb) as image:
                x = 200 * (cell % cols) + (200 - image.width) // 2
                y = cell_height * (cell // cols) + (130 - image.height) // 2
                sheet.paste(image, (x, y))
            if samples is not None:
                draw.text((200 * (cell % cols) + 5, cell_height * (cell // cols) + 132),
                          f"{row['decoded_source_ms']} ms | {selection['reason'].replace('_', ' ')}", fill="white")
            cells.append({"cell": cell, **selection, **row})
    if not any(row["decoded_source_ms"] is not None for row in cells):
        raise CutonautError("EVIDENCE_EMPTY", "No decoded frame in the requested interval")
    sheet.save(root / filename, quality=88)
    index = f"{item['id']}-index.json"
    write_json(root / index, cells)
    return [filename, index], {"video_stream_index": video, "frames": len(cells)}


def local_audio_metrics(cache, entry, stream, start, end, window_ms=250):
    def measure():
        with tempfile.TemporaryDirectory(prefix="local-audio-", dir=cache.project.root / "cache") as work:
            pcm = decode_audio(entry, stream, start, end, Path(work) / "audio.f32")
        return audio_windows(pcm, start, end, window_ms)

    key = ["audio-windows-v1", entry["fingerprint"], stream, start, end]
    if window_ms != 250:
        key.append(window_ms)
    return cache.json("local", key, measure)[1]


class LocalASR:
    def __init__(self, cache, model, device, language, fallback, prompt=None):
        self.cache, self.model, self.device, self.language = cache, model, device, language
        self.fallback = fallback
        self.prompt = prompt
        self.backend = None
        self.model_stamp = None

    def close(self):
        if self.backend:
            self.backend.close()

    def prepare(self):
        if not self.model:
            raise CutonautError("ASR_MODEL_REQUIRED", "Use --model to select local weights for transcription")
        if missing := missing_model_files(self.model):
            raise CutonautError("ASR_MODEL_REQUIRED", f"Model is missing {', '.join(missing)}")
        if self.model_stamp is None:
            from importlib.metadata import PackageNotFoundError, version
            try:
                self.versions = [version("faster-whisper"), version("ctranslate2")]
            except PackageNotFoundError as error:
                raise CutonautError("ASR_NOT_INSTALLED", "Install cutonaut[asr] to transcribe", exit_code=3) from error
            self.model_stamp = model_key(self.model)
            if self.device == "auto" and self.fallback:
                self.backend = Transcriber(self.model, self.device, self.language, self.prompt, self.fallback)
        return self.backend.device if self.backend else "cuda" if self.device == "auto" else self.device

    def rows(self, entry, stream, start, end):
        device = self.prepare()

        def recognize():
            if self.backend is None:
                self.backend = Transcriber(self.model, device, self.language, self.prompt)
            with tempfile.TemporaryDirectory(prefix="local-asr-", dir=self.cache.project.root / "cache") as work:
                pcm = decode_audio(entry, stream, start, end, Path(work) / "audio.f32")
            segments, detected = self.backend.transcribe(pcm)
            records = transcript_rows(segments, start, start, end, {**entry, "id": "cached"}, stream,
                                      clamp_to_range=True)
            return {"language": detected, "device": self.backend.device, "compute_type": self.backend.compute_type,
                    "rows": [{key: value for key, value in row.items() if key not in {"source_id", "segment_id"}}
                             for row in records]}

        key = ["local-whisper-v2", entry["fingerprint"], stream, start, end, device, self.language,
               self.versions, self.model_stamp]
        if self.prompt is not None:
            key.append(self.prompt)
        _, data = self.cache.json("asr", key, recognize)
        backend = {key: data[key] for key in ("language", "device", "compute_type")}
        backend.update(method="faster-whisper", version=self.versions[0], ctranslate2=self.versions[1],
                       model_fingerprints=self.model_stamp, vocabulary_hint_used=bool(self.prompt))
        return bind_transcript(data["rows"], entry["id"], stream), backend

MAX_EXACT_MS = 10000
MAX_EXACT_BATCH_MS = 60000
EXACT_AUDIO_WINDOW_MS = 20
EXACT_PAUSE_MS = 80


def visual_changes(cache, entry, stream, start, end):
    """Run the scene-change heuristic on native decoded frames in a short range."""
    def measure():
        args = media_input(entry["path"], start)
        _, _, stderr = ffmpeg(
            ["-copyts", "-start_at_zero", *args[:-2], "-t", seconds(end - start), *args[-2:],
             "-map", f"0:{stream}", "-an", "-vf", "scale=256:-2,select='gt(scene,0.35)',showinfo",
             "-fps_mode", "passthrough", "-f", "null", "-"], level="info")
        stamps = presentation_times(stderr)
        return [{"type": "visual_change_candidate", "timestamp_ms": round(stamp),
                 "source_time_ms": str(stamp), "stream_index": stream,
                 "detector": "ffmpeg_scene_native_frames_0.35"} for stamp in stamps if start <= stamp < end]

    return cache.json("visual", ["native-scenes-v2", entry["fingerprint"], stream, start, end], measure)[1]

