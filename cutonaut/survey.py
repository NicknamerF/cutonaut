"""Bounded preliminary inspection of all registered audio streams."""
import hashlib
from pathlib import Path
import tempfile

import numpy as np

from .analysis import Transcriber, audio_windows, decode_audio, transcript_rows
from .common import digest, write_json

SAMPLE_MS = 5000
SAMPLE_COUNT = 5


def sample_ranges(duration):
    length = min(SAMPLE_MS, max(1, duration // SAMPLE_COUNT))
    starts = [(duration - length) * index // (SAMPLE_COUNT - 1) for index in range(SAMPLE_COUNT)]
    return [(start, start + length) for start in sorted(set(starts))]


def survey_audio(project, source, *, model=None, device="auto", language=None, allow_cpu_fallback=False):
    entry = project.resource(source, ("source",))
    duration = entry["metadata"]["duration_ms"]
    ranges = sample_ranges(duration)
    tracks = [stream for stream in entry["metadata"]["streams"] if stream["kind"] == "audio"]
    transcriber = Transcriber(model, device, language, None, allow_cpu_fallback) if model and tracks else None
    results = []
    try:
        with tempfile.TemporaryDirectory(prefix="survey-", dir=project.root / "cache") as work:
            for track in tracks:
                index = track["stream_index"]
                samples, examples, activity = [], [], []
                pcm_hash = hashlib.sha256()
                for start, end in ranges:
                    pcm = decode_audio(entry, index, start, end, Path(work) / "sample.f32")
                    pcm_hash.update(pcm.tobytes())
                    rows = audio_windows(pcm, start, end)
                    silent_ms = sum(row["end_ms"] - row["start_ms"] for row in rows
                                    if row["rms_dbfs"] is None or row["rms_dbfs"] < -50)
                    rms = float(np.sqrt(np.mean(np.square(pcm), dtype=np.float64)))
                    peak = float(np.max(np.abs(pcm)))
                    activity.append(peak > 0)
                    samples.append({"start_ms": start, "end_ms": end,
                                    "rms_dbfs": round(20 * np.log10(rms), 2) if rms else None,
                                    "sample_peak_dbfs": round(20 * np.log10(peak), 2) if peak else None,
                                    "silence_fraction": round(silent_ms / (end - start), 4)})
                    if transcriber and peak:
                        segments, detected = transcriber.transcribe(pcm)
                        rows = transcript_rows(segments, start, start, end, entry, index)
                        examples.extend({**{k: row[k] for k in ("start_ms", "end_ms", "avg_logprob",
                                                               "no_speech_probability")},
                                         "text": row["text"][:240], "language": detected} for row in rows[:2])
                results.append({"stream": track, "samples": samples, "examples": examples,
                                "speech_indication": ("asr_text" if examples else "no_asr_text" if transcriber
                                                      else "not_assessed"),
                                "sample_pcm_sha256": pcm_hash.hexdigest(), "any_sample_signal": any(activity)})
        project.assert_stable()
    finally:
        if transcriber:
            transcriber.close()
    for track in results:
        index = track["stream"]["stream_index"]
        track["possible_duplicates"] = [other["stream"]["stream_index"] for other in results
                                        if other is not track and
                                        other["sample_pcm_sha256"] == track["sample_pcm_sha256"]]
        track["stream_index"] = index
    asr_order = sorted(results, key=lambda row: (not row["examples"], not row["any_sample_signal"]))
    report = {"source_id": source, "fingerprint": entry["fingerprint"], "duration_ms": duration,
              "sampled_ms_per_stream": sum(end - start for start, end in ranges), "tracks": results,
              "asr_backend": transcriber.status() if transcriber else None,
              "recommendations": {"asr_review_order": [row["stream_index"] for row in asr_order],
                                  "mix_audition": [row["stream_index"] for row in results],
                                  "mix_guidance": "Audition isolated streams for roles and headroom. Verify sampled duplicates before summing."},
              "method": {"silence": "250 ms mono RMS below -50 dBFS", "duplicates": "Exact sampled mono PCM match",
                         "speech": "Local ASR examples when a model is supplied. Sparse samples can miss speech."}}
    path = project.root / "export" / ("audio-survey-" + digest(report)[:20] + ".json")
    write_json(path, report)
    return {"survey_file": str(path), "source_id": source, "stream_count": len(tracks),
            "sampled_ms_per_stream": report["sampled_ms_per_stream"], "recommendations": report["recommendations"]}

