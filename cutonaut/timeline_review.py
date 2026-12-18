"""Bounded OUTPUT evidence from the same composition and mix used by preview."""

from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np

from .analysis import rows_for
from .audio import mix_audio, pcm_input
from .common import write_json
from .event_cards import get_card, list_cards
from .media import ffmpeg
from .output_mapping import cut_frames, source_map
from .timeline import require
from .video import even, render_video


CONCAT = ["-f", "concat", "-safe", "0", "-protocol_whitelist", "file,pipe"]


def review_profile(tl):
    scale = min(1., 640 / max(tl.output["width"], tl.output["height"]))
    return replace(tl, output={**tl.output, "width": even(tl.output["width"] * scale),
                               "height": even(tl.output["height"] * scale), "quality": "review"},
                   warnings=list(tl.warnings))


def spans_where(mask):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    return zip(edges[::2], edges[1::2])


def visual_cues(tl, concat, work, stage, name, lo, hi, allow_media):
    pixels = work / "luma.bin"
    outputs = [*CONCAT, "-i", concat, "-map", "0:v:0", "-vf", "scale=96:54,format=gray",
               "-threads", "1", "-f", "rawvideo", pixels]
    files = []
    frames = sorted({lo, (lo + hi - 1) // 2, hi - 1})
    if allow_media:
        for index, frame in enumerate(frames):
            file = f"{name}-frame-{index}.png"
            outputs.extend(["-map", "0:v:0", "-vf", f"select=eq(n\\,{frame-lo})",
                            "-frames:v", "1", "-threads", "1", "-update", "1", stage / file])
            files.append(file)
    ffmpeg(outputs)
    luma = np.fromfile(pixels, dtype=np.uint8).reshape(-1, 96 * 54)
    require(len(luma) == hi - lo, "VIDEO_QC", "Unexpected decoded OUTPUT evidence frame count")
    warnings = [{"code": "BLACK_FRAMES", "start_frame": lo + int(start), "end_frame": lo + int(end)}
                for start, end in spans_where((luma <= 16).mean(axis=1) >= .98)]
    return warnings, [{"file": file, "frame": frame, "at_ms": float(tl.frame_time(frame))}
                      for file, frame in zip(files, frames)]


def dbfs(samples):
    return float(20 * np.log10(max(1e-10, np.sqrt(np.mean(samples ** 2)))))


def audio_cues(tl, pcm, lo, cuts):
    audio = np.fromfile(pcm, dtype="<f4").reshape(-1, tl.output["audio_channels"])
    step = tl.sample_rate // 50
    levels = np.array([dbfs(audio[pos:pos + step]) for pos in range(0, len(audio), step)])
    warnings = [{"code": "LONG_QUIET_SPAN", "start_sample": lo + int(start) * step,
                 "end_sample": lo + min(len(audio), int(end) * step)}
                for start, end in spans_where(levels < -50)
                if min(len(audio), end * step) - start * step >= tl.sample_rate]
    for cut in cuts:
        pos = tl.sample(tl.frame_time(cut["frame"])) - lo
        if not step <= pos <= len(audio) - step:
            continue
        before, after = dbfs(audio[pos - step:pos]), dbfs(audio[pos:pos + step])
        jump = float(np.max(np.abs(audio[pos] - audio[pos - 1])))
        if (abs(before - after) >= 18 and max(before, after) >= -35) or jump >= .12:
            warnings.append({"code": "ABRUPT_AUDIO", "frame": cut["frame"], "before_dbfs": round(before, 1),
                             "after_dbfs": round(after, 1), "sample_jump": round(jump, 4)})
    return warnings


def transcript(project, state, mapped, full):
    records, warnings = [], []
    complete = {(span.path, span.kind, span.origin): span for span in full}
    for span in mapped:
        if span.kind != "audio" or span.item.entry["kind"] != "source":
            continue
        low, high = span.bounds
        original = complete[span.path, span.kind, span.origin]
        audio_lo, audio_hi = original.bounds
        for stream in span.item.streams:
            for row in rows_for(project, state, span.media_id, "word_transcript", low, high, stream):
                words = []
                for word in row["words"]:
                    a, b = word["start_ms"], word["end_ms"]
                    output = sorted((span.output_at(max(a, low)), span.output_at(min(b, high))))
                    words.append({**word, "output_start_ms": float(output[0]), "output_end_ms": float(output[1])})
                    for edge in (audio_lo, audio_hi):
                        if low <= edge <= high and a < edge < b:
                            warnings.append({"code": "POSSIBLE_CUT_WORD", "item_path": list(span.path),
                                             "source_ms": float(edge), "stream_index": stream})
                if any(low <= edge <= high and row["start_ms"] < edge < row["end_ms"]
                       for edge in (audio_lo, audio_hi)):
                    warnings.append({"code": "POSSIBLE_CUT_UTTERANCE", "item_path": list(span.path),
                                     "stream_index": stream})
                output = sorted((span.output_at(max(low, row["start_ms"])),
                                 span.output_at(min(high, row["end_ms"]))))
                records.append({**row, "item_path": list(span.path), "words": words,
                                "output_start_ms": float(output[0]), "output_end_ms": float(output[1])})
    return sorted(records, key=lambda row: row["output_start_ms"]), warnings


def repeated_source(mapped, full):
    for span in mapped:
        if span.item.entry["kind"] != "source":
            continue
        a, b = span.bounds
        for other in full:
            if (span.kind, span.media_id, span.item.streams) != (other.kind, other.media_id, other.item.streams):
                continue
            if span.path == other.path or span.start < other.end and other.start < span.end:
                continue
            c, d = other.bounds
            if min(b, d) - max(a, c) >= 250:
                yield {"code": "REUSED_SOURCE", "media_id": span.media_id,
                       "item_path": list(span.path), "other_item_path": list(other.path)}
                break


def context_coverage(project, full, selected):
    if not selected:
        return []
    cards = {key: get_card(project, key) for key in selected}
    for card in list_cards(project):
        if any(link["card_id"] in selected and link["relation"] in {"context_for", "precedes"}
               for link in card.get("links", [])):
            cards[card["card_id"]] = card
    rows = []
    for card in cards.values():
        start, end = card["start_ms"], card["end_ms"]
        row = {"card_id": card["card_id"], "revision": card["revision"], "title": card["title"]}
        for kind in ("video", "audio"):
            cursor, covered = start, 0
            for low, high in sorted(span.bounds for span in full
                                    if span.kind == kind and span.media_id == card["source_id"]):
                a, b = max(cursor, low), min(end, high)
                if a < b:
                    covered += b - a
                    cursor = b
            row[kind + "_coverage"] = round(float(covered / (end - start)), 4)
        rows.append(row)
    return rows


class OutputEvidence:
    def __init__(self, project, timeline):
        self.project = project
        self.tl = review_profile(timeline)
        self.full = source_map(self.tl, 0, self.tl.duration)
        self.cuts = cut_frames(self.tl, self.full)
        self.state = project.analysis(self.tl.plan["analysis_id"])

    def item(self, query, stage, allow_media):
        tl, project = self.tl, self.project
        name = query["id"]
        start, end = (query[key] for key in ("start_ms", "end_ms"))
        require(0 <= start < end <= tl.duration, "REVIEW_RANGE", "Use a nonempty interval within OUTPUT")
        lo, hi = tl.frame(start), tl.frame(end)
        require(lo < hi, "REVIEW_RANGE", "Interval contains no frame")
        low, high = tl.frame_time(lo), tl.frame_time(hi)
        mapped = source_map(tl, low, high)
        cuts = [cut for cut in self.cuts if lo <= cut["frame"] < hi]
        words, warnings = transcript(project, self.state, mapped, self.full)
        warnings.extend(repeated_source(mapped, self.full))
        cards = context_coverage(project, self.full, query.get("card_ids", []))
        warnings.extend({"code": "CONTEXT_COVERAGE", "card_id": card["card_id"]} for card in cards
                        if min(card["video_coverage"], card["audio_coverage"]) < 1)
        files = []
        sample_lo, sample_hi = tl.sample(low), tl.sample(high)
        with project.workspace() as work:
            work = Path(work)
            concat, codec, video_cache = render_video(tl, project, work, lo, hi, "cpu")
            visual, frames = visual_cues(tl, concat, work, stage, name, lo, hi, allow_media)
            warnings.extend(visual)
            files.extend(frame["file"] for frame in frames)
            pcm, audio_cache = mix_audio(tl, project, work, sample_lo, sample_hi)
            warnings.extend(audio_cues(tl, pcm, sample_lo, cuts))
            if allow_media:
                files.append(f"{name}-mix.wav")
                ffmpeg([*pcm_input(pcm, tl), "-c:a", "pcm_f32le", stage / files[-1]])
        details = f"{name}-timeline.json"
        write_json(stage / details, {"time_space": "OUTPUT", "plan_id": tl.plan["plan_id"],
                                     "first_frame": lo, "end_frame": hi, "first_sample": sample_lo,
                                     "end_sample": sample_hi, "mapping": [span.document() for span in mapped],
                                     "cuts": cuts, "transcript": words, "cards": cards, "frames": frames,
                                     "mix_phase": "post_bus_pre_master", "warnings": warnings, "encoder": codec,
                                     "cache": {**video_cache, **audio_cache}})
        return {"id": name, "time_space": "OUTPUT", "start_ms": start, "end_ms": end,
                "status": "ready", "files": [details, *files],
                "metadata": {"warning_counts": dict(Counter(row["code"] for row in warnings)),
                             "transcript_rows": len(words), "cut_count": len(cuts), "card_count": len(cards)}}


def review_cuts(project, tl, offset, count, radius, cards, allow_media=False):
    from uuid import uuid4

    from .exchange import evidence

    require(0 <= offset and 1 <= count <= 20 and 1 <= radius <= 5000 and 2 * radius * count <= 60000,
            "REVIEW_RANGE", "Use a nonnegative offset, 1..20 cuts and up to 60 seconds per batch")
    cuts = cut_frames(tl, source_map(tl, 0, tl.duration))
    items = []
    for cut in cuts[offset:offset + count]:
        # Include the frame before the join even on low-fps timelines.
        start = max(0, min(int(cut["at_ms"]) - radius, int(tl.frame_time(cut["frame"] - 1))))
        end = min(int(tl.duration), max(int(cut["at_ms"]) + radius, int(cut["at_ms"]) + 1))
        if end > start:
            items.append({"id": f"cut-{cut['frame']}", "type": "output_review",
                          "start_ms": start, "end_ms": end, "card_ids": cards})
    page = {"total": len(cuts), "offset": offset, "next_offset": offset + count
            if offset + count < len(cuts) else None}
    if not items:
        return {"plan_id": tl.plan["plan_id"], "page": page, "items": []}
    request = {"kind": "evidence_request", "protocol_version": tl.plan["protocol_version"],
               "request_id": "cuts-" + uuid4().hex, "project_id": project.id, "plan_id": tl.plan["plan_id"],
               "items": items}
    return {**evidence(project, request, allow_media, timeline=tl), "page": page}
