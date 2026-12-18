"""Measured audio cues for locating passages to audition."""

from pathlib import Path
import tempfile

import numpy as np

from .analysis import AUDIO_RATE, audio_windows, decode_audio, silence_events


SPECTRAL_WINDOW_MS = 250
BANDS_HZ = (0, 250, 1000, 3000, 8001)


def level_change(left, right, stream, window_ms=250):
    if left["end_ms"] != right["start_ms"] or any(
            row["end_ms"] - row["start_ms"] != window_ms for row in (left, right)):
        return None
    before, after = (max(-80, row["rms_dbfs"] if row["rms_dbfs"] is not None else -80)
                     for row in (left, right))
    if max(before, after) >= -40 and abs(after - before) >= 12:
        return {"type": "level_change", "timestamp_ms": right["start_ms"], "stream_index": stream,
                "detector": f"adjacent_mono_rms_{window_ms}ms", "delta_db": round(after - before, 2),
                "before_dbfs_floor_80": before, "after_dbfs_floor_80": after}
    return None


def level_events(windows, end, stream, window_ms=250, pause_ms=500):
    for row in silence_events(windows, end, stream, minimum=pause_ms, window_ms=window_ms):
        yield {**row, "type": "quiet_span"}
    for left, right in zip(windows, windows[1:]):
        if cue := level_change(left, right, stream, window_ms):
            yield cue
    for row in windows:
        if row["near_clip_fraction"] >= .01:
            yield {"type": "near_full_scale", "start_ms": row["start_ms"], "end_ms": row["end_ms"],
                   "stream_index": stream, "detector": "mono_samples_abs_ge_0.999",
                   "sample_fraction": row["near_clip_fraction"]}


def spectral_events(signal, start, stream):
    step = AUDIO_RATE * SPECTRAL_WINDOW_MS // 1000
    count = len(signal) // step
    if count < 4:
        return
    frames = signal[:count * step].reshape(count, step)
    power = np.abs(np.fft.rfft(frames * np.hanning(step), axis=1)) ** 2
    hz = np.fft.rfftfreq(step, d=1 / AUDIO_RATE)
    bands = np.stack([power[:, (hz >= lo) & (hz < hi)].sum(axis=1)
                      for lo, hi in zip(BANDS_HZ, BANDS_HZ[1:])], axis=1)
    totals = bands.sum(axis=1, keepdims=True)
    shares = bands / np.maximum(totals, 1e-12)
    audible = np.mean(frames ** 2, axis=1) >= 10 ** -4.5
    for i in range(2, count - 1):
        block = shares[i - 2:i + 2]
        if not audible[i - 2:i + 2].all():
            continue
        before, after = block[:2].mean(axis=0), block[2:].mean(axis=0)
        stable = all(np.abs(pair[0] - pair[1]).sum() <= .4 for pair in (block[:2], block[2:]))
        change = float(np.abs(before - after).sum() / 2)
        if stable and change >= .45:
            yield {"type": "spectral_balance_change", "timestamp_ms": start + i * SPECTRAL_WINDOW_MS,
                   "stream_index": stream, "detector": "mono_stft_4band_sustained_v1",
                   "band_edges_hz": list(BANDS_HZ), "distance": round(change, 3),
                   "before_energy_share": before.round(3).tolist(), "after_energy_share": after.round(3).tolist()}


def audio_events(cache, entry, stream, start, end, window_ms, pause_ms):
    def measure():
        with tempfile.TemporaryDirectory(prefix="audio-events-", dir=cache.project.root / "cache") as work:
            pcm = decode_audio(entry, stream, start, end, Path(work) / "audio.f32")
        return [*level_events(audio_windows(pcm, start, end, window_ms), end, stream, window_ms, pause_ms),
                *spectral_events(pcm, start, stream)]

    key = ["audio-events-v1", entry["fingerprint"], stream, start, end, window_ms, pause_ms]
    return cache.json("audio", key, measure)[1]
