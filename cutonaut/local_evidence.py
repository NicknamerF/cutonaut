"""Bounded evidence computed directly from a registered source."""
from fractions import Fraction
from pathlib import Path
import re
import shutil
import tempfile

from PIL import Image, ImageDraw

from .analysis import (Transcriber, audio_windows, decode_audio, model_key,
                       bind_transcript, transcript_rows)
from .asr_environment import missing_model_files
from .common import CutonautError, write_json
from .media import ffmpeg, media_input, seconds
from .performance import backend, measured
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


def frame_key(entry, stream, start, end, width, height):
    return ["source-frame-v2", entry["fingerprint"], stream, start, end, width, height]


def frame_at(cache, entry, stream, start, end, target, width=640, height=360, prepared=None):
    """Select the first decoded presentation timestamp at or after start."""
    def extract(path):
        if prepared:
            stamp, image_path = prepared
            shutil.copyfile(image_path, path)
        else:
            _, _, stderr = ffmpeg(
                ["-copyts", "-start_at_zero", *media_input(entry["path"], start), "-map", f"0:{stream}",
                 "-an", "-vf", f"showinfo,scale={width}:{height}:force_original_aspect_ratio=decrease,setsar=1",
                 "-frames:v", "1", "-threads", "1", "-update", "1", path], level="info")
            backend("source_video_decode", "ffmpeg_cpu")
            stamp = next(presentation_times(stderr), None)
        if not path.is_file() or stamp is None or not start <= stamp < end:
            raise CutonautError("EVIDENCE_EMPTY", "No decoded frame in the requested interval")
        with Image.open(path) as image:
            image.load()
        image.save(path, quality=88, comment=str(stamp).encode("ascii"))

    cache.image(frame_key(entry, stream, start, end, width, height), target, extract)
    with Image.open(target) as image:
        stamp = Fraction(image.info["comment"].decode("ascii"))
    return {"requested_source_ms": start, "decoded_source_ms": round(stamp),
            "decoded_source_time_ms": str(stamp)}


@measured("frame_batch")
def dense_frames(entry, stream, stamps, end, work):
    """Reuse a single seek for densely spaced cache misses; retain exact decoded PTS."""
    prepared = {}
    groups = []
    for stamp in sorted(set(stamps)):
        if (not groups or len(groups[-1]) >= 16 or stamp - groups[-1][-1] > 2000
                or stamp - groups[-1][0] > 16000):
            groups.append([])
        groups[-1].append(stamp)
    for index, group in enumerate(groups):
        if len(group) < 4:
            continue
        first, last = group[0], min(end, group[-1] + 1000)
        prefix = f"group-{index}-"
        args = media_input(entry["path"], first)
        crossing = "+".join(
            f"gte(t+1e-10,{seconds(stamp)})*if(isnan(prev_selected_t),1,lt(prev_selected_t+1e-10,{seconds(stamp)}))"
            for stamp in group)
        labels = "".join(f"[thumb{i}]" for i in range(len(group)))
        filters = [f"[0:{stream}]trim=start={seconds(first)}:end={seconds(last)},select='{crossing}',"
                   f"showinfo,scale=200:130:force_original_aspect_ratio=decrease,setsar=1,split={len(group)}{labels}"]
        outputs = []
        paths = []
        for number, stamp in enumerate(group):
            filters.append(f"[thumb{number}]select='gte(t+1e-10,{seconds(stamp)})'[still{number}]")
            file = work / f"{prefix}{number:03d}.jpg"
            paths.append(file)
            # Independent still encoders keep the per-frame JPEG rate control used by frame_at.
            outputs.extend(["-map", f"[still{number}]", "-an", "-frames:v", "1",
                            "-threads", "1", "-update", "1", file])
        try:
            _, _, log = ffmpeg(
                ["-copyts", "-start_at_zero", *args[:-2], "-t", seconds(last-first), *args[-2:],
                 "-filter_complex", ";".join(filters), *outputs], level="info")
        except CutonautError:
            continue
        backend("source_video_decode", "ffmpeg_cpu")
        positions = sorted(set(presentation_times(log)))
        for stamp, file in zip(group, paths):
            pts = next((pts for pts in positions if stamp <= pts < last), None)
            if pts is not None and file.is_file():
                prepared[stamp] = pts, file
    return prepared


@measured("evidence_frames")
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
        work = Path(work)
        thumb = work / "cell.jpg"
        requested = [sample["requested_source_ms"] if samples is not None else sample for sample in stamps]
        missing = [stamp for stamp in requested if
                   not cache.image_available(frame_key(entry, video, stamp, end, 200, 130))]
        prepared = dense_frames(entry, video, missing, end, work)
        for cell, sample in enumerate(stamps):
            selection = sample if samples is not None else {"requested_source_ms": sample}
            stamp = selection["requested_source_ms"]
            try:
                row = frame_at(cache, entry, video, stamp, end, thumb, width=200, height=130,
                               prepared=prepared.get(stamp))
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
        pcm = cache.pcm(entry, stream, start, end, decode_audio)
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
            pcm = self.cache.pcm(entry, stream, start, end, decode_audio)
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

