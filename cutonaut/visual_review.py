"""Bounded visual measurements and representative-frame selection."""

from fractions import Fraction
from pathlib import Path
import tempfile

import numpy as np

from .common import CutonautError
from .local_evidence import presentation_times
from .media import ffmpeg, media_input, seconds
from .performance import measured

WIDTH, HEIGHT = 96, 54
MAX_DECODED_FRAMES = 2400
CHANGE_THRESHOLD = .10


@measured("visual_sampling")
def decode_samples(entry, stream, start, end, exact, folder):
    filters = [f"trim=start={seconds(start)}:end={seconds(end)}"]
    if not exact:
        # Keep source PTS. A small tolerance avoids skipping aligned frames due to float error.
        filters.append(r"select=isnan(prev_selected_t)+gte(t-prev_selected_t\,0.249999)")
    filters.extend([f"scale={WIDTH}:{HEIGHT}:flags=area", "format=gray", "showinfo"])
    with tempfile.TemporaryDirectory(prefix="visual-review-", dir=folder) as work:
        path = Path(work) / "frames.raw"
        args = media_input(entry["path"], start)
        _, _, stderr = ffmpeg(
            ["-copyts", "-start_at_zero", *args[:-2], "-t", seconds(end - start), *args[-2:],
             "-map", f"0:{stream}", "-an", "-vf", ",".join(filters), "-fps_mode", "passthrough",
             "-frames:v", str(MAX_DECODED_FRAMES + 1), "-threads", "1", "-f", "rawvideo", path],
            level="info")
        pixels = np.fromfile(path, dtype=np.uint8).reshape(-1, HEIGHT, WIDTH)
    pts = list(presentation_times(stderr))
    if len(pts) != len(pixels) or any(t < start or t >= end for t in pts):
        raise CutonautError("VISUAL_TIMING", "Could not match visual samples to source timestamps")
    if len(pts) > MAX_DECODED_FRAMES:
        raise CutonautError("EVIDENCE_LIMIT", "Too many native frames. Use a shorter exact interval")
    return pts, pixels


def visual_samples(cache, entry, stream, start, end, exact=False):
    def measure():
        pts, pixels = decode_samples(entry, stream, start, end, exact, cache.project.root / "cache")
        black = np.mean(pixels <= 16, axis=(1, 2))
        diffs = np.abs(np.diff(pixels.astype(np.int16), axis=0))
        motion = np.mean(diffs, axis=(1, 2)) / 255
        return [{"timestamp_ms": min(end - 1, round(t)), "source_time_ms": str(t), "black_fraction": round(float(black[i]), 4),
                 "luma_difference": round(float(motion[i - 1]), 5) if i else None,
                 "identical_to_previous": bool(not diffs[i - 1].any()) if i else None}
                for i, t in enumerate(pts)]

    key = ["visual-luma-96x54-v1", entry["fingerprint"], stream, start, end, exact]
    return cache.json("visual", key, measure)


def visual_spans(samples, stream):
    for kind, predicate, pair in (
        ("black_sample_run", lambda row: row["black_fraction"] >= .98, False),
        ("static_sample_run", lambda row: row["luma_difference"] is not None
         and row["luma_difference"] <= .005, True),
        ("repeated_sample_run", lambda row: row["identical_to_previous"], True),
    ):
        first = None
        last = None
        for row in [*samples, None]:
            contiguous = (last is not None and row is not None
                          and row["timestamp_ms"] - last["timestamp_ms"] <= 500)
            qualifies = row is not None and predicate(row)
            if first is not None and not (contiguous and qualifies):
                low, high = first["timestamp_ms"], last["timestamp_ms"]
                if high - low >= 500:
                    yield {"type": kind, "stream_index": stream, "start_ms": low, "end_ms": high,
                           "detector": "sampled_luma96x54_v1", "last_sample_source_time_ms": last["source_time_ms"]}
                first = None
            if first is None and qualifies and (contiguous or not pair):
                first = last if pair else row
            last = row


def representative_samples(samples, start, end, count):
    """Cover the interval and spend part of the budget on high-change neighborhoods."""
    if not samples:
        return []
    chosen = {}
    baseline_count = (count + 1) // 2

    def choose(i, reason):
        if i not in chosen:
            chosen[i] = {**samples[i], "requested_source_ms": int(Fraction(samples[i]["source_time_ms"])),
                         "reason": reason}

    changes = sorted((i for i, row in enumerate(samples) if (row["luma_difference"] or 0) >= CHANGE_THRESHOLD),
                     key=lambda i: (-(samples[i]["luma_difference"] or 0), i))
    # Reserve coverage while selecting the change itself and available neighbors.
    change_budget = count - baseline_count
    for i in changes:
        for index, reason in ((i, "luma_change"), (i - 1, "before_change"), (i + 1, "after_change")):
            if len(chosen) >= change_budget:
                break
            if 0 <= index < len(samples):
                choose(index, reason)
        if len(chosen) >= change_budget:
            break

    coverage_count = count - len(chosen)
    for j in range(coverage_count):
        target = Fraction(start) + Fraction((2 * j + 1) * (end - start), 2 * coverage_count)
        remaining = (i for i in range(len(samples)) if i not in chosen)
        nearest = min(remaining, key=lambda i: abs(samples[i]["timestamp_ms"] - target), default=None)
        if nearest is None or len(chosen) >= count:
            break
        choose(nearest, "interval_coverage")
    return [chosen[i] for i in sorted(chosen)]
