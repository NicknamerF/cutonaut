import importlib.metadata
import re
import time
from pathlib import Path

import numpy as np

from .analysis_cache import Checkpoints
from .asr_worker import CudaWorker, infer_model, load_model
from .common import CutonautError, digest, notice, read_json, timestamp, write_json
from .media import ffmpeg, media_input, seconds
from .asr_environment import missing_model_files
from .performance import backend as record_backend, measured, sample_asr_vram
from .project import stream_of


CHUNK_MS = 300000
AUDIO_RATE = 16000
FRAME_EVENT = re.compile(r"pts_time:([0-9.e+-]+)")


@measured("analysis_audio_decode")
def decode_audio(entry, stream, start, end, path):
    record_backend("analysis_audio_decode", "ffmpeg_cpu")
    duration = end - start
    ffmpeg([*media_input(entry["path"], start), "-map", f"0:{stream}", "-vn",
            "-af", f"aresample={AUDIO_RATE}:async=1:first_pts=0,apad",
            "-t", seconds(duration), "-ac", "1", "-f", "f32le", path])
    return np.fromfile(path, dtype="<f4")


@measured("analysis_audio_metrics")
def audio_windows(signal, start, end, window_ms=250):
    step = AUDIO_RATE * window_ms // 1000
    rows = []
    for offset in range(0, len(signal), step):
        samples = signal[offset:offset + step]
        rms = float(np.sqrt(np.mean(samples * samples, dtype=np.float64)))
        peak = float(np.abs(samples).max())
        t0 = start + offset * 1000 // AUDIO_RATE
        t1 = min(end, t0 + round(len(samples) * 1000 / AUDIO_RATE))
        rows.append({"start_ms": t0, "end_ms": t1,
                     "rms_dbfs": round(20 * np.log10(rms), 2) if rms else None,
                     "sample_peak_dbfs": round(20 * np.log10(peak), 2) if peak else None,
                     "near_clip_fraction": round(float(np.mean(np.abs(samples) >= .999)), 5)})
    return rows


@measured("analysis_scenes")
def scenes(entry, stream, start, end):
    _, _, stderr = ffmpeg([*media_input(entry["path"], start), "-map", f"0:{stream}", "-an",
                          "-t", seconds(end - start), "-vf",
                          f"trim=duration={seconds(end - start)},fps=4,scale=256:-2,select='gt(scene,0.35)',showinfo",
                          "-f", "null", "-"], level="info")
    return [start + round(float(match) * 1000) for match in FRAME_EVENT.findall(stderr)]


class Transcriber:
    def __init__(self, model, device, language, prompt, allow_cpu_fallback=False):
        self.path = Path(model).resolve()
        if missing := missing_model_files(self.path):
            raise CutonautError("ASR_MODEL_REQUIRED", f"{self.path} is missing {', '.join(missing)}", exit_code=3)
        self.language = language
        self.prompt = prompt
        self.worker = None
        self.device = "cuda" if device == "auto" else device
        self.fallback_reason = None
        self.elapsed_s = None
        began = time.monotonic()
        try:
            self.prepare()
        except CutonautError as error:
            if device != "auto" or not allow_cpu_fallback:
                raise
            self.device = "cpu"
            self.fallback_reason = str(error)
            notice(f"CUDA ASR failed ({error}). CPU fallback authorized.")
            self.prepare()
        self.elapsed_s = round(time.monotonic() - began, 3)

    @measured("asr_model_and_probe")
    def prepare(self):
        self.compute_type = "int8_float16" if self.device == "cuda" else "int8"
        try:
            if self.device == "cuda":
                self.worker = CudaWorker(self.path, self.language, self.prompt, self.compute_type)
            else:
                self.model = load_model(self.path, self.device, self.compute_type)
            sample = np.sin(np.arange(AUDIO_RATE, dtype=np.float32) * np.float32(2 * np.pi * 440 / AUDIO_RATE)) * .05
            self.transcribe(sample, probe=True)
        except (ImportError, RuntimeError, ValueError, OSError) as error:
            self.close()
            raise CutonautError("ASR_FAILED", f"Faster Whisper {self.device}: {error}", exit_code=3) from error
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.worker:
            self.worker.close()
            self.worker = None

    @measured("asr_inference")
    def transcribe(self, samples, probe=False):
        try:
            if self.worker:
                result = self.worker.transcribe(samples, probe)
                if not probe:
                    sample_asr_vram(self.worker.process.pid)
            else:
                result = infer_model(self.model, samples, self.language or ("en" if probe else None), self.prompt, probe)
            record_backend("asr", f"{self.device}:{self.compute_type}")
            return result
        except (RuntimeError, ValueError, OSError) as error:
            if probe:
                raise
            raise CutonautError("ASR_FAILED", f"Faster Whisper {self.device}: {error}", exit_code=3) from error

    def status(self):
        return {"device": self.device, "compute_type": self.compute_type, "elapsed_s": self.elapsed_s,
                "fallback_reason": self.fallback_reason}


def verify_asr(model, device, allow_cpu_fallback=False):
    transcriber = Transcriber(model, device, "en", None, allow_cpu_fallback)
    try:
        return transcriber.status()
    finally:
        transcriber.close()


def transcript_rows(segments, base, start, end, entry, stream, *, clamp_to_range=False):
    first = start if clamp_to_range else 0
    last = min(end, entry["metadata"]["duration_ms"]) if clamp_to_range else entry["metadata"]["duration_ms"]
    records = []
    for segment in segments:
        words = []
        for word in segment["words"] or ():
            low, high = (base + round(value * 1000) for value in (word["start"], word["end"]))
            if start <= (low + high) / 2 < end:
                words.append({"start_ms": max(first, low), "end_ms": min(last, high),
                              "text": word["word"], "probability": word["probability"]})
        low, high = (base + round(value * 1000) for value in (segment["start"], segment["end"]))
        if words:
            low, high = words[0]["start_ms"], words[-1]["end_ms"]
            text = "".join(word["text"] for word in words).strip()
        elif segment["words"] or not (start <= (low + high) / 2 < end):
            continue
        else:
            text = segment["text"].strip()
        if not text:
            continue
        source_id = entry["id"]
        records.append({"segment_id": f"seg_{digest([source_id, stream, low, high, text])[:18]}",
                        "source_id": source_id, "stream_index": stream, "start_ms": max(first, low),
                        "end_ms": min(last, high), "text": text,
                        "words": words, "speaker_id": None, "avg_logprob": segment["avg_logprob"],
                        "no_speech_probability": segment["no_speech_prob"]})
    return records


def feature(status, **extra):
    return {"status": status, **extra}


def model_key(path):
    root = Path(path).resolve()
    files = ("model.bin", "config.json", "tokenizer.json", "preprocessor_config.json", "vocabulary.json", "vocabulary.txt")
    from .common import file_hash
    return {name: file_hash(root / name) for name in files if (root / name).is_file()}


def silence_events(rows, end, stream, threshold=-50, minimum=500, window_ms=250):
    silence = None
    for row in [*rows, {"start_ms": end, "rms_dbfs": 0}]:
        level = row["rms_dbfs"]
        if level is None or level < threshold:
            silence = row["start_ms"] if silence is None else silence
        elif silence is not None:
            if row["start_ms"] - silence >= minimum:
                yield {"type": "silence", "stream_index": stream, "start_ms": silence,
                       "end_ms": row["start_ms"],
                       "detector": f"mono_rms_{window_ms}ms_below_{threshold}dBFS"}
            silence = None


@measured("analysis")
def analyze(project, *, sources=None, streams=None, model=None, skip_asr=False,
            device="auto", language=None, prompt=None, allow_cpu_fallback=False, refresh=(), visual_review=False):
    if not skip_asr and not model:
        raise CutonautError("ASR_MODEL_REQUIRED", "Use --model to select local weights or --skip-asr", exit_code=3)
    if skip_asr and model:
        raise CutonautError("ASR_OPTIONS", "Choose either --model or --skip-asr")
    if model and (missing := missing_model_files(model)):
        raise CutonautError("ASR_MODEL_REQUIRED", f"{model} is missing {', '.join(missing)}", exit_code=3)
    model_stamp = model_key(model) if model else None
    try:
        asr_version = (importlib.metadata.version("faster-whisper"),
                       importlib.metadata.version("ctranslate2")) if model else None
    except importlib.metadata.PackageNotFoundError as error:
        raise CutonautError("ASR_NOT_INSTALLED", "Install cutonaut[asr] to transcribe", exit_code=3) from error
    selected = sources or [key for key, entry in project.media.items() if entry["kind"] == "source"]
    if not selected or len(selected) != len(set(selected)):
        raise CutonautError("ANALYSIS_SOURCES", "Select one or more distinct sources")
    entries = [project.resource(source, ("source",)) for source in selected]
    if streams is not None:
        if len(entries) != 1 or len(streams) != len(set(streams)) or len(streams) > 8:
            raise CutonautError("ANALYSIS_STREAMS", "Choose up to eight distinct audio streams of one selected source")
        for index in streams:
            stream_of(entries[0], "audio", index)
        entries = [{**entries[0], "audio_streams": list(streams)}]
    cache = Checkpoints(project, refresh)
    root = cache.root
    chunks = {}
    transcriber = None
    backend = "cuda" if device == "auto" else device
    if model and device == "auto" and allow_cpu_fallback and any(entry["audio_streams"] for entry in entries):
        transcriber = Transcriber(model, device, language, prompt, allow_cpu_fallback)
        backend = transcriber.device

    def recognize(entry, stream, start, end):
        nonlocal transcriber
        if transcriber is None:
            transcriber = Transcriber(model, backend, language, prompt)
            notice(f"ASR backend ready: {transcriber.device} ({transcriber.compute_type}).")
        first = max(0, start - 5000)
        last = min(entry["metadata"]["duration_ms"], end + 5000)
        signal = cache.pcm(entry, stream, first, last, decode_audio)
        segments, detected = transcriber.transcribe(signal)
        rows = transcript_rows(segments, first, start, end, {**entry, "id": "cached"}, stream)
        return {"language": detected, "device": transcriber.device, "compute_type": transcriber.compute_type,
                "rows": [{key: value for key, value in row.items() if key not in {"segment_id", "source_id"}}
                         for row in rows]}
    asr_used = {}
    cached_count = 0
    processed_count = 0
    processed_ms = 0
    started = time.monotonic()
    try:
        for entry in entries:
            source = entry["id"]
            duration = entry["metadata"]["duration_ms"]
            video = next((stream for stream in entry["metadata"]["streams"] if stream["kind"] == "video"), None)
            chunks[source] = []
            for start in range(0, duration, CHUNK_MS):
                end = min(start + CHUNK_MS, duration)
                scope = [entry["fingerprint"], start, end]
                part = {"start_ms": start, "end_ms": end, "audio": {}, "transcripts": {}, "visual": None}
                chunks[source].append(part)
                before = sum(row["misses"] for row in cache.stats.values())
                if video:
                    index = video["stream_index"]
                    part["visual"], _ = cache.json("visual", ["scenes-4fps-035-v1", *scope, index],
                                                   lambda: scenes(entry, index, start, end))
                    if visual_review:
                        from .visual_review import visual_samples

                        part["visual_samples"], _ = visual_samples(cache, entry, index, start, end)
                for stream in entry["audio_streams"]:
                    part["audio"][str(stream)], _ = cache.json(
                        "audio", ["mono-16k-250ms-v1", *scope, stream],
                        lambda: audio_windows(cache.pcm(entry, stream, start, end, decode_audio), start, end))
                    if model:
                        key = ["whisper-overlap-5s-v1", *scope, duration, stream, asr_version, model_stamp,
                               backend, language, prompt]
                        part["transcripts"][str(stream)], result = cache.json(
                            "asr", key, lambda: recognize(entry, stream, start, end))
                        asr_used[result["device"]] = result["compute_type"]
                if before == sum(row["misses"] for row in cache.stats.values()):
                    cached_count += 1
                    continue
                processed_count += 1
                processed_ms += end - start
                elapsed = time.monotonic() - started
                factor = elapsed * 1000 / processed_ms
                eta = (duration - end) / 1000 * factor
                notice(f"Analysis {source}: {timestamp(end)} / {timestamp(duration)} "
                       f"(elapsed {elapsed:.1f}s, ETA ~{eta:.0f}s, RTF {factor:.3f})")
    finally:
        if transcriber:
            transcriber.close()
    has_audio = any(entry["audio_streams"] for entry in entries)
    has_video = any(any(s["kind"] == "video" for s in entry["metadata"]["streams"]) for entry in entries)
    audio_coverage, video_coverage, word_coverage = [], [], []
    for entry in entries:
        scope = {"source_id": entry["id"], "start_ms": 0, "end_ms": entry["metadata"]["duration_ms"]}
        for stream in entry["audio_streams"]:
            row = {**scope, "stream_index": stream}
            audio_coverage.append(row)
            if asr_used:
                word_coverage.append(row)
        video = next((stream for stream in entry["metadata"]["streams"] if stream["kind"] == "video"), None)
        if video:
            video_coverage.append({**scope, "stream_index": video["stream_index"]})
    asr = feature("ready" if asr_used else "not_run", method="faster-whisper",
                  version=asr_version[0] if asr_version else None, ctranslate2=asr_version[1] if asr_version else None,
                  devices=asr_used, model_fingerprints=model_stamp, language=language, coverage=word_coverage)
    if transcriber and transcriber.fallback_reason:
        asr["fallback_reason"] = transcriber.fallback_reason
    features = {"transcript": asr, "word_times": feature(asr["status"], accuracy="estimated", coverage=word_coverage),
                "audio_metrics": feature("ready" if has_audio else "unavailable", method="mono_16k_rms_peak",
                                         window_ms=250, coverage=audio_coverage),
                "silence": feature("ready" if has_audio else "unavailable", coverage=audio_coverage),
                "scene_changes": feature("ready" if has_video else "unavailable", method="ffmpeg_scene_4fps",
                                         coverage=video_coverage),
                "speakers": feature("not_run"), "sound_events": feature("not_run")}
    if visual_review:
        features["visual_review"] = feature("ready" if has_video else "unavailable",
                                            method="sampled_luma96x54_v1", coverage=video_coverage)
    key = digest([project.id, chunks, features])[:20]
    revision = {"analysis_id": f"a_{key}", "sources": selected, "chunks": chunks, "features": features,
                "fingerprints": {entry["id"]: entry["fingerprint"] for entry in entries},
                "audio_streams": {entry["id"]: entry["audio_streams"] for entry in entries}}
    project.assert_stable()
    write_json(root / "manifests" / f"a_{key}.json", revision)
    elapsed = time.monotonic() - started
    return {"analysis_id": revision["analysis_id"], "features": features, "cached_chunks": cached_count,
            "cache": dict(cache.stats),
            "processed_chunks": processed_count, "processed_media_ms": processed_ms, "elapsed_s": round(elapsed, 3),
            "rtf": round(elapsed * 1000 / processed_ms, 5) if processed_ms else None}


def read_checkpoint(root, name):
    path = root / name
    if not path.is_file():
        raise CutonautError("ANALYSIS_CACHE_MISSING", "Analysis data was removed. Run analyze again.")
    data = read_json(path, 32 * 1024**2)
    if len(path.stem) == 64 and digest(data) != path.stem:
        raise CutonautError("ANALYSIS_CACHE_INVALID", "Analysis data is incompatible. Run analyze again.")
    return data


def bind_transcript(rows, source, stream):
    return [{**row, "source_id": source, "segment_id": "seg_" + digest(
        [source, stream, row["start_ms"], row["end_ms"], row["text"]])[:18]} for row in rows]


def checkpoint_rows(root, part, source, kind, stream):
    if "metrics" in part:  # Existing analysis revisions remain readable.
        name = part["words"] if kind == "word_transcript" else part["metrics"]
        if not name:
            return []
        doc = read_checkpoint(root, name)
        if kind == "word_transcript":
            return doc["tracks"].get(str(stream), {"rows": []})["rows"]
        if kind == "audio_metrics":
            return doc["audio"].get(str(stream), [])
        return doc["events"]
    if kind == "word_transcript":
        name = part["transcripts"].get(str(stream))
        if not name:
            return []
        return bind_transcript(read_checkpoint(root, name)["rows"], source, stream)
    if kind == "audio_metrics":
        name = part["audio"].get(str(stream))
        return read_checkpoint(root, name) if name else []
    rows = []
    for index, name in part["audio"].items():
        rows.extend(silence_events(read_checkpoint(root, name), part["end_ms"], int(index)))
    if part["visual"]:
        rows.extend({"type": "scene_change", "timestamp_ms": stamp, "detector": "ffmpeg_scene_4fps_0.35"}
                    for stamp in read_checkpoint(root, part["visual"]))
    return rows


def rows_for(project, state, source, kind, start, end, stream=None):
    root = project.root / "cache" / "analysis"
    previous_word = None
    for part in state["chunks"].get(source, []):
        if part["end_ms"] + 5000 <= start or part["start_ms"] - 5000 >= end:
            continue
        rows = checkpoint_rows(root, part, source, kind, stream)
        for row in rows:
            if "timestamp_ms" in row:
                if start <= row["timestamp_ms"] < end:
                    yield row
            elif row["start_ms"] < end and start < row["end_ms"]:
                if kind == "word_transcript":
                    words = []
                    for word in row["words"]:
                        if word["start_ms"] >= end or word["end_ms"] <= start:
                            continue
                        if previous_word and word["text"].strip().casefold() == previous_word["text"].strip().casefold() and (
                            word["start_ms"] < previous_word["end_ms"] and previous_word["start_ms"] < word["end_ms"]
                        ):
                            continue
                        words.append(word)
                        previous_word = word
                    if row["words"] and not words:
                        continue
                    row = {**row, "words": words}
                yield row
