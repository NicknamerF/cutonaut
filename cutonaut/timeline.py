from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

from uniseg.graphemecluster import grapheme_cluster_boundaries

from .common import CutonautError, digest, identifier, read_json
from .contracts import EFFECT_ANIM, ENVELOPES, MASK_PARAMS, MAX_DURATION, MAX_ITEMS, PEAK_LIMIT_FILTERS, POST_FX, VISUAL_FILTERS, validate_doc
from .curves import rect_in_bounds
from .media import hardware
from .project import stream_of


def frac(value):
    return Fraction(str(value))


def nearest(value):
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def ceil(value):
    return -(-value.numerator // value.denominator)


def require(condition, code, message, path=""):
    if not condition:
        raise CutonautError(code, message, path)


def unique(value, seen, path):
    identifier(value)
    require(value.casefold() not in seen, "DUPLICATE_ID", f"Duplicate ID: {value}", path)
    seen.add(value.casefold())


@dataclass
class Segment:
    start: Fraction
    duration: Fraction
    rate: Fraction
    to_rate: Fraction

    def at(self, local):
        return self.start + self.rate * local + (self.to_rate - self.rate) * local * local / (2 * self.duration)

    @property
    def end(self):
        return self.at(self.duration)


@dataclass
class Item:
    id: str
    type: str
    start: Fraction
    duration: Fraction
    options: dict = field(default_factory=dict)
    entry: dict | None = None
    streams: tuple = ()
    segments: list = field(default_factory=list)
    cross_in: Fraction = Fraction(0)
    cross_out: Fraction = Fraction(0)
    curve_in: str = "equal_power"
    curve_out: str = "equal_power"
    clip: bool = False
    luts: dict = field(default_factory=dict)
    sequence: Timeline | None = None
    cross_easing: str = "linear"
    cross_type: str = "crossfade"
    cross_direction: str | None = None

    @property
    def end(self):
        return self.start + self.duration


@dataclass
class Track:
    id: str
    items: list = field(default_factory=list)
    options: dict = field(default_factory=dict)


@dataclass
class Timeline:
    plan: dict
    output: dict
    duration: Fraction
    video: list = field(default_factory=list)
    audio: list = field(default_factory=list)
    buses: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    sequence_id: str | None = None
    alpha_mode: str = "opaque"

    @property
    def fps(self):
        return Fraction(self.output["fps_num"], self.output["fps_den"])

    @property
    def sample_rate(self):
        return self.output["audio_sample_rate_hz"]

    def frame(self, ms):
        return ceil(ms * self.fps / 1000)

    def sample(self, ms):
        return ceil(ms * self.sample_rate / 1000)

    def frame_time(self, frame):
        return frame * 1000 / self.fps

    def warn(self, code, message, path=""):
        self.warnings.append({"severity": "warning", "code": code, "path": path, "message": message})

    def mapping(self):
        rows = []
        for track in [*self.video, *self.audio]:
            for item in track.items:
                row = {"item_id": item.id, "track_id": track.id, "type": item.type,
                       "output_start_ms": round(item.start, 6), "output_end_ms": round(item.end, 6)}
                row["output_start_ms"] = float(row["output_start_ms"])
                row["output_end_ms"] = float(row["output_end_ms"])
                if item.type in {"audio", "tone", "sequence_audio"}:
                    row.update(start_sample=self.sample(item.start), end_sample=self.sample(item.end))
                else:
                    row.update(start_frame=self.frame(item.start), end_frame=self.frame(item.end))
                if item.clip:
                    row["clip_id"] = item.id
                if item.cross_in:
                    row["transition_in_ms"] = float(item.cross_in)
                if item.entry:
                    key = "source_id" if item.entry["kind"] == "source" else "asset_id"
                    row.update({key: item.entry["id"], "streams": list(item.streams),
                                "fingerprint": item.entry["fingerprint"]})
                local = Fraction(0)
                maps = []
                for segment in item.segments:
                    maps.append({"element_start_ms": float(local), "duration_ms": float(segment.duration),
                                 "source_start_ms": float(segment.start), "source_end_ms": float(segment.end),
                                 "from_rate": float(segment.rate), "to_rate": float(segment.to_rate)})
                    local += segment.duration
                if item.options.get("tail_ms"):
                    maps.append({"element_start_ms": float(local), "duration_ms": item.options["tail_ms"],
                                 "type": "synthetic_silence"})
                if maps:
                    row["retime"] = maps
                if item.sequence:
                    row.update(sequence_id=item.sequence.sequence_id, source_time_space="SEQ",
                               instances=item.sequence.instance_mapping(item, [item.id]))
                row["effects"] = [effect.get("effect_id", effect.get("command_id"))
                                  for effect in item.options.get("effects", [])]
                rows.append(row)
        return rows

    def instance_mapping(self, parent, ancestry):
        source = parent.segments[0]
        result = []
        tracks = self.audio if parent.type == "sequence_audio" else self.video
        for track in tracks:
            for item in track.items:
                low, high = max(item.start, source.start), min(item.end, source.end)
                if high <= low:
                    continue
                row = {"instance_path": [*ancestry, item.id], "type": item.type,
                       "seq_start_ms": float(low), "seq_end_ms": float(high),
                       "parent_element_start_ms": float(low - source.start), "parent_element_end_ms": float(high - source.start)}
                if item.entry:
                    row["media_id"] = item.entry["id"]
                if item.sequence:
                    row["sequence_id"] = item.sequence.sequence_id
                    row["instances"] = item.sequence.instance_mapping(item, row["instance_path"])
                result.append(row)
        return result

    def document(self):
        return {"kind": "compiled_timeline", "project_id": self.plan["project_id"],
                "analysis_id": self.plan["analysis_id"], "plan_id": self.plan["plan_id"], "output": self.output,
                "nominal_duration_ms": float(self.duration), "duration_ms": round(self.frame_time(self.frame(self.duration))),
                "frames": self.frame(self.duration), "samples": self.sample(self.frame_time(self.frame(self.duration))),
                "timeline": self.mapping(), "diagnostics": self.warnings}


DEFAULT_OUTPUT = {"width": 1920, "height": 1080, "fps_num": 30, "fps_den": 1, "container": "mp4",
                  "video_codec": "h264", "quality": "standard", "audio_codec": "aac",
                  "audio_sample_rate_hz": 48000, "audio_channels": 2, "background": "#000000"}


def check_rect(rect, path):
    require(frac(rect["x"]) + frac(rect["w"]) <= 1 and frac(rect["y"]) + frac(rect["h"]) <= 1,
            "INVALID_RECT", "Rectangle exceeds its normalized coordinate space", path)


def check_text(value, path):
    require(all(ord(char) >= 32 or char in "\n\t" for char in value), "TEXT_CONTROL",
            "Text may contain Unicode, newlines and tabs; remove other control characters", path)


def check_corner_pin(effect, item, path):
    corners = [(frac(row["x"]), frac(row["y"])) for row in effect["params"]["corners"]]
    for index, (ax, ay) in enumerate(corners):
        bx, by = corners[(index + 1) % 4]
        cx, cy = corners[(index + 2) % 4]
        require((bx-ax)*(cy-by) - (by-ay)*(cx-bx) > Fraction(1, 100000),
                "PERSPECTIVE_GEOMETRY", "Corners must form a clockwise convex quad ordered TL, TR, BR, BL", path)
    tr = item.options.get("transform", {})
    require(item.type in {"image", "video", "sequence_video"} and not any(
        tr.get(key) for key in ("flip_x", "flip_y", "rotation_deg")
    ) and not any(curve["property"].startswith("transform.") for curve in item.options.get("animations", [])),
            "PERSPECTIVE_SCOPE", "Corner pin requires media with a fixed unrotated, unflipped transform", path)


def check_animation(curves, duration, options, path):
    seen = set()
    for curve in curves:
        name, keys = curve["property"], curve["keyframes"]
        require(name not in seen, "DUPLICATE_ANIMATION", f"Duplicate animation {name}", path)
        seen.add(name)
        times = [k["offset_ms"] for k in keys]
        require(times[0] == 0 and times[-1] <= duration and times == sorted(set(times)),
                "INVALID_KEYFRAMES", "Keyframes must start at zero and increase within duration", path)
        require("interpolation" not in keys[-1], "INVALID_KEYFRAMES", "Last key has no interpolation", path)
        parts = name.split(".")
        value = options
        if parts[0] == "effects":
            target = next((fx for fx in options.get("effects", []) if fx["effect_id"] == parts[1]), None)
            require(target is not None and parts[2] in EFFECT_ANIM[target["type"]],
                    "ANIMATION_TARGET", f"Unknown animatable effect parameter {name}", path)
            value = target["params"].get(parts[2])
        elif parts[0] == "masks":
            masks = [*options.get("masks", []), *(fx["mask"] for fx in options.get("effects", []) if "mask" in fx)]
            target = next((mask for mask in masks if mask["mask_id"] == parts[1]), None)
            require(target is not None and parts[2] in MASK_PARAMS, "ANIMATION_TARGET", f"Unknown mask {name}", path)
            value = target.get(parts[2])
        else:
            for part in parts:
                value = value.get(part)
                if value is None:
                    break
        require(value is None or value == keys[0]["value"], "KEYFRAME_BASE_CONFLICT",
                f"Static {name} differs from its first keyframe", path)


def check_composition_text(text, text_duration, path):
    if "counter" in text:
        for field in ("prefix", "suffix"):
            check_text(text["counter"].get(field, ""), path)
        return
    content = text["content"]
    check_text(content, path)
    boundaries = set(grapheme_cluster_boundaries(content))
    end = 0
    for span in sorted(text.get("spans", []), key=lambda row: row["start_char"]):
        a, b = span["start_char"], span["end_char"]
        require(a in boundaries and b in boundaries and end <= a < b,
                "TEXT_SPAN", "Spans must be disjoint, nonempty grapheme ranges", path)
        end = b
    for highlight in text.get("highlights", []):
        a, b = highlight["start_char"], highlight["end_char"]
        require(a in boundaries and b in boundaries and a < b and
                0 <= highlight["start_ms"] < highlight["end_ms"] <= text_duration,
                "TEXT_HIGHLIGHT", "Highlight requires a grapheme range and an interval inside the element", path)


def check_effects(effects, duration, tl, path, *, audio=False, legacy=False, seen=None):
    ids = set() if seen is None else seen
    for index, effect in enumerate(effects):
        where = f"{path}/{index}"
        unique(effect["command_id" if legacy else "effect_id"], ids, where)
        start, end = effect.get("start_ms", 0), effect.get("end_ms", duration)
        require(("start_ms" in effect) == ("end_ms" in effect) and 0 <= start < end <= nearest(duration),
                "EFFECT_OUT_OF_BOUNDS", "Effect interval must fit inside the element", where)
        kind = effect["type"]
        params = effect if legacy else effect["params"]
        if kind in {"crop", "blur_region"}:
            check_rect(params, where)
        if not audio and kind in VISUAL_FILTERS:
            missing = set(VISUAL_FILTERS[kind]) - set(hardware()["filters"])
            require(not missing, "FILTER_UNAVAILABLE", f"FFmpeg needs {', '.join(sorted(missing))}", where)
        if audio and kind not in ENVELOPES:
            require(start == 0 and end == nearest(duration), "EFFECT_INTERVAL_UNSUPPORTED",
                    f"{kind} requires a full-element interval", where)
            if "frequency_hz" in params:
                require(params["frequency_hz"] < tl.sample_rate / 2, "NYQUIST", "Frequency must be below Nyquist", where)
            if kind == "pitch_shift":
                require("rubberband" in hardware()["filters"], "FILTER_UNAVAILABLE", "FFmpeg needs rubberband", where)
            if kind == "denoise":
                require("afftdn" in hardware()["filters"], "FILTER_UNAVAILABLE", "FFmpeg needs afftdn", where)


def check_stream(entry, stream, path):
    require(stream.get("color_transfer") not in {"smpte2084", "arib-std-b67"}, "HDR_UNSUPPORTED",
            f"HDR input requires explicit tone mapping: {entry['id']}", path)


def segment_list(item, entry, path):
    retime = item["retime"]
    cursor = Fraction(retime["source_start_ms"])
    duration = entry["metadata"]["duration_ms"]
    segments = []
    for i, row in enumerate(retime["segments"]):
        part = f"{path}/retime/segments/{i}"
        mode = row["mode"]
        first = frac(row.get("rate", row.get("from_rate", 0)))
        last = frac(row.get("to_rate", first))
        require(mode == "hold" or (abs(first) >= Fraction(1, 10) and abs(last) >= Fraction(1, 10) and first * last > 0),
                "RETIME_RATE", "Rate magnitude must be at least 0.1 and ramps cannot cross zero", part)
        segment = Segment(cursor, Fraction(row["duration_ms"]), first, last)
        require(0 <= cursor <= duration and 0 <= segment.end <= duration and (mode != "hold" or cursor < duration),
                "SOURCE_BOUNDS", f"Retime exceeds media duration {duration} ms", part)
        if first < 0:
            require(item["type"] == "video" and abs(cursor - segment.end) <= 12000
                    and abs(cursor - segment.end) * 120 <= 900000,
                    "REVERSE_LIMIT", "Reverse requires video and at most 7500 ms of input per segment", part)
        segments.append(segment)
        cursor = segment.end
    require(sum(s.duration for s in segments) + item.get("tail_ms", 0) == item["duration_ms"],
            "RETIME_DURATION", "Retime duration plus tail must equal item duration", path)
    return segments


def source_for(project, state, media_id, kinds, path):
    entry = project.resource(media_id, kinds, path)
    if entry["kind"] == "source":
        require(state["fingerprints"].get(media_id) == entry["fingerprint"],
                "ANALYSIS_SOURCE", f"Source {media_id} is outside this analysis revision", path)
    return entry


def legacy_overlay(project, command, start, parent, path):
    kind = command["type"]
    cfg = dict(command)
    if kind == "caption":
        check_text(cfg["text"], path)
    animation = cfg.pop("opacity_keyframes", None)
    duration = Fraction(command["end_ms"] - command["start_ms"])
    if animation:
        cfg["animations"] = [{"property": "opacity", "keyframes": animation}]
        check_animation(cfg["animations"], duration, cfg, path)
    entry = None
    if kind == "image_overlay":
        entry = project.resource(command["asset_id"], ("image",), path)
    cfg["legacy_overlay"] = True
    cfg["parent_clip"] = parent
    return Item(command["command_id"], "image" if entry else "text", start + command["start_ms"], duration, cfg, entry)


def compile_legacy(tl, project, state):
    plan = tl.plan
    video, audio = Track("video"), Track("audio")
    overlays, bed = Track("overlays"), Track("audio_bed")
    ids, command_ids = set(), set()
    cursor = Fraction(0)
    for index, row in enumerate(plan["timeline"]):
        path = f"/timeline/{index}"
        item_id = row["clip_id"]
        unique(item_id, ids, path)
        entry = source_for(project, state, row["source_id"], ("source",), path)
        stream = stream_of(entry, "video", path=path)
        check_stream(entry, stream, path)
        lo, hi = row["in_ms"], row["out_ms"]
        require(lo < hi <= entry["metadata"]["duration_ms"], "SOURCE_BOUNDS", "Invalid clip source interval", path)
        speed = frac(row.get("speed", 1))
        duration = Fraction(hi - lo) / speed
        transition = row.get("transition_in", {"type": "cut"})
        overlap = Fraction(transition.get("duration_ms", 0))
        curve = transition.get("audio_curve", "equal_power")
        if overlap:
            require(video.items and overlap < duration and
                    overlap + video.items[-1].cross_in < video.items[-1].duration,
                    "TRANSITION_BOUNDS", "Transition must leave a positive non-overlapped part of both clips", path)
            video.items[-1].cross_out = overlap
            audio.items[-1].cross_out = overlap
            audio.items[-1].curve_out = curve
        start = cursor - overlap
        cursor = start + duration
        check_effects(row.get("video_effects", []), duration, tl, path + "/video_effects", legacy=True, seen=command_ids)
        check_effects(row.get("audio_effects", []), duration, tl, path + "/audio_effects",
                      legacy=True, seen=command_ids, audio=True)
        for kind in ("crop", "color", "zoom", "fade_video"):
            effects = sorted((fx for fx in row.get("video_effects", []) if fx["type"] == kind),
                             key=lambda fx: fx["start_ms"])
            require(all(a["end_ms"] <= b["start_ms"] for a, b in zip(effects, effects[1:])),
                    "EFFECT_OVERLAP", f"Overlapping {kind} effects", path)
        segments = [Segment(Fraction(lo), duration, speed, speed)]
        cfg = {"fit": row.get("fit", "contain"), "effects": [fx for fx in row.get("video_effects", [])
               if fx["type"] not in ("caption", "image_overlay")]}
        cfg["overlays"] = [legacy_overlay(project, fx, Fraction(0), item_id, path)
                           for fx in row.get("video_effects", []) if fx["type"] in ("caption", "image_overlay")]
        video.items.append(Item(item_id, "video", start, duration, cfg, entry, (stream["stream_index"],),
                                segments, overlap, clip=True))
        streams = tuple(row.get("audio_streams", entry["audio_streams"]))
        require(len(set(streams)) == len(streams), "DUPLICATE_STREAM", "Repeated audio stream", path)
        for stream_index in streams:
            stream_of(entry, "audio", stream_index, path)
        stream_gains = {gain["stream_index"]: gain["gain_db"] for gain in row.get("stream_gains", [])}
        require(len(stream_gains) == len(row.get("stream_gains", [])) and stream_gains.keys() <= set(streams),
                "STREAM_GAIN", "Set each selected stream gain at most once", path + "/stream_gains")
        audio.items.append(Item(item_id, "audio", start, duration,
                                {"effects": row.get("audio_effects", []), "stream_gains": stream_gains},
                                entry, streams, segments, overlap, curve_in=curve, clip=True))
    tl.duration = cursor
    check_effects(plan.get("overlays", []), cursor, tl, "/overlays", legacy=True, seen=command_ids)
    for command in plan.get("overlays", []):
        overlays.items.append(legacy_overlay(project, command, Fraction(0), None, "/overlays"))
    for index, row in enumerate(plan.get("audio_bed", [])):
        path = f"/audio_bed/{index}"
        unique(row["clip_id"], ids, path)
        entry = project.resource(row["asset_id"], ("audio",), path)
        stream = stream_of(entry, "audio", path=path)
        start, lo, hi = row["start_ms"], row["in_ms"], row["out_ms"]
        duration = hi - lo
        require(0 < duration and hi <= entry["metadata"]["duration_ms"] and start + duration <= cursor,
                "SOURCE_BOUNDS", "Music ranges must fit asset and output", path)
        require(row.get("fade_in_ms", 0) + row.get("fade_out_ms", 0) <= duration, "FADE_BOUNDS",
                "Music fades exceed duration", path)
        cfg = {"audio": {"gain_db": row.get("gain_db", -18)}, "bed": row}
        bed.items.append(Item(row["clip_id"], "audio", Fraction(start), Fraction(duration), cfg, entry,
                              (stream["stream_index"],), [Segment(Fraction(lo), Fraction(duration), Fraction(1), Fraction(1))]))
    tl.video, tl.audio = [video, overlays], [audio, bed]


def compile_composition(tl, project, state, item_ids, resolve_sequence=None):
    composition = tl.plan["composition"]
    tl.duration = Fraction(composition["duration_ms"])
    track_ids, bus_ids = set(), {"master"}
    for row in composition.get("audio_buses", []):
        unique(row["bus_id"], bus_ids, "/composition/audio_buses")
        check_animation(row.get("animations", []), tl.duration, row, "/composition/audio_buses")
        tl.buses[row["bus_id"]] = row
    for bus, row in tl.buses.items():
        if "ducking" in row:
            trigger = row["ducking"]["trigger_bus_id"]
            require(trigger != bus and trigger in tl.buses and "ducking" not in tl.buses[trigger],
                    "DUCKING_REFERENCE", "Trigger must be another declared bus without ducking", "/composition/audio_buses")
    for track_set, tracks in (("video_tracks", tl.video), ("audio_tracks", tl.audio)):
        is_audio = track_set == "audio_tracks"
        for index, row in enumerate(composition[track_set]):
            path = f"/composition/{track_set}/{index}"
            unique(row["track_id"], track_ids, path)
            if is_audio:
                require(row.get("bus_id", "master") in {"master", *tl.buses},
                        "UNKNOWN_BUS", "Audio track references an undeclared bus", path)
                check_animation(row.get("animations", []), tl.duration, row, path)
            track = Track(row["track_id"], options=row)
            tracks.append(track)
            for i, data in enumerate(row["items"]):
                where = f"{path}/items/{i}"
                unique(data["item_id"], item_ids, where)
                start, duration = Fraction(data["start_ms"]), Fraction(data["duration_ms"])
                require(start + duration <= tl.duration, "ITEM_BOUNDS", "Element exceeds composition duration", where)
                item = Item(data["item_id"], data["type"], start, duration, data)
                if item.type in {"video", "audio"}:
                    media_id = data.get("source_id", data.get("asset_id"))
                    kinds = ("source",) if "source_id" in data else (("audio", "video") if is_audio else ("video",))
                    item.entry = source_for(project, state, media_id, kinds, where)
                    stream = stream_of(item.entry, item.type, data["stream_index"], where)
                    item.streams = (stream["stream_index"],)
                    if not is_audio:
                        check_stream(item.entry, stream, where)
                    item.segments = segment_list(data, item.entry, where)
                elif item.type == "image":
                    item.entry = project.resource(data["asset_id"], ("image",), where)
                elif item.type in {"sequence_video", "sequence_audio"}:
                    item.sequence = resolve_sequence(data["sequence_id"], where)
                    retime = data["retime"]
                    segments = retime["segments"]
                    require(len(segments) == 1 and segments[0]["mode"] == "rate" and segments[0]["rate"] == 1,
                            "SEQUENCE_RETIME", "Nested items require exactly one rate=1 segment", where)
                    time = Fraction(segments[0]["duration_ms"])
                    span = Segment(Fraction(retime["source_start_ms"]), time, Fraction(1), Fraction(1))
                    require(time + data.get("tail_ms", 0) == duration and span.end <= item.sequence.duration,
                            "SEQUENCE_BOUNDS", "Nested time mapping exceeds SEQ or mismatches element duration", where)
                    item.segments = [span]
                elif item.type == "adjustment":
                    require(tl.alpha_mode == "opaque", "ADJUSTMENT_ALPHA",
                            "Adjustment requires an opaque local canvas in this build", where)
                elif item.type == "text":
                    check_composition_text(data["text"], duration, where + "/text")
                    for curve in data.get("animations", []):
                        name = curve["property"]
                        if name in {"text.counter.value", "text.reveal_fraction"}:
                            require(("counter" in data["text"]) == (name == "text.counter.value"),
                                    "ANIMATION_TARGET", f"Incompatible text field {name}", where)
                check_animation(data.get("animations", []), duration, data, where)
                if "crop" in data or any(c["property"].startswith("crop.") for c in data.get("animations", [])):
                    # Preserve existing solid/text plans, where crop was accepted but had no visual effect.
                    require(item.type in {"video", "image", "sequence_video"} or
                            not any(c["property"].startswith("crop.") for c in data.get("animations", [])),
                            "ANIMATION_TARGET", "Crop animation requires a media element", where)
                    crop = data.get("crop", {"x": 0, "y": 0, "w": 1, "h": 1})
                    check_rect(crop, where)
                    require(rect_in_bounds(data, "crop", crop), "INVALID_RECT", "Animated crop exceeds source", where)
                mask_ids = set()
                masks = list(data.get("masks", []))
                for effect in data.get("effects", []):
                    if mask := effect.get("mask"):
                        space = "canvas" if effect["type"] in POST_FX else "element"
                        require(mask["space"] == space and item.type != "adjustment", "MASK_SPACE",
                                f"Effect mask requires {space} space on a visual element", where)
                        masks.append(mask)
                for mask in masks:
                    unique(mask["mask_id"], mask_ids, where)
                    check_rect(mask, where)
                    require(rect_in_bounds(data, f"masks.{mask['mask_id']}", mask), "INVALID_RECT",
                            "Animated mask exceeds its coordinate space", where)
                if data.get("blend_mode", "normal") != "normal":
                    missing = set(VISUAL_FILTERS["blend_modes"]) - set(hardware()["filters"])
                    require(not missing, "FILTER_UNAVAILABLE", f"FFmpeg needs {', '.join(sorted(missing))}", where)
                check_effects(data.get("effects", []), duration, tl, where + "/effects", audio=is_audio)
                for effect in data.get("effects", []):
                    if effect["type"] == "lut3d":
                        asset = effect["params"]["lut_asset_id"]
                        item.luts[asset] = project.resource(asset, ("lut3d",), where + "/effects")
                    if effect["type"] == "corner_pin":
                        check_corner_pin(effect, item, where + "/effects")
                warps = sorted((fx for fx in data.get("effects", []) if fx["type"] == "corner_pin"),
                               key=lambda fx: fx.get("start_ms", 0))
                require(all(a.get("end_ms", duration) <= b.get("start_ms", 0) for a, b in zip(warps, warps[1:])),
                        "EFFECT_OVERLAP", "Corner pin intervals cannot overlap", where + "/effects")
                transform = {**data.get("transform", {}), **{
                    row["property"].split(".")[1]: row["keyframes"][0]["value"]
                    for row in data.get("animations", []) if row["property"].startswith("transform.")}}
                require(frac(transform.get("width_rel", 1)) * frac(transform.get("scale_x", 1)) <= 4 and
                        frac(transform.get("height_rel", 1)) * frac(transform.get("scale_y", 1)) <= 4,
                        "TRANSFORM_LIMIT", "Effective dimensions exceed 4 times canvas", where)
                if is_audio:
                    channel = data.get("audio", {})
                    for curve in data.get("animations", []):
                        if curve["property"] == "audio.pan" and tl.output["audio_channels"] == 1:
                            require(all(key["value"] == 0 for key in curve["keyframes"]), "PAN_MONO",
                                    "Pan requires stereo output", where)
                        if item.type == "tone" and curve["property"] == "audio.gain_db":
                            require(all(key["value"] <= -6 for key in curve["keyframes"]), "TONE_GAIN",
                                    "Tone gain cannot exceed -6 dB", where)
                    require(tl.output["audio_channels"] == 2 or not channel.get("pan"), "PAN_MONO",
                            "Pan requires stereo output", where)
                    require(item.type != "tone" or channel.get("gain_db", -18) <= -6,
                            "TONE_GAIN", "Tone gain cannot exceed -6 dB", where)
                track.items.append(item)
            track.items.sort(key=lambda i: i.start)
            if not is_audio:
                compile_visual_transitions(track, row.get("transitions", []), path)
    if tl.video:
        base = tl.video[0].items
        if not base or base[0].start or base[-1].end < tl.duration or any(a.end < b.start for a, b in zip(base, base[1:])):
            tl.warn("BASE_TRACK_GAPS", "The first video track has gaps; lower canvas or other layers can be visible")


def compile_visual_transitions(track, transitions, path):
    refs = {(row["from_item_id"], row["to_item_id"]): row for row in transitions}
    require(len(refs) == len(transitions), "DUPLICATE_TRANSITION", "Repeated transition", path)
    for previous, current in zip(track.items, track.items[1:]):
        transition = refs.pop((previous.id, current.id), None)
        overlap = previous.end - current.start
        if transition:
            require(current.type != "adjustment" and previous.type != "adjustment" and
                    overlap == transition["duration_ms"] and overlap < current.duration and
                    overlap + previous.cross_in < previous.duration,
                    "TRANSITION_BOUNDS", "Transition must match adjacent overlap and leave a non-overlapped part", path)
            current.cross_in, previous.cross_out = overlap, overlap
            current.cross_easing = transition.get("easing", "linear")
            current.cross_type = transition["type"]
            current.cross_direction = transition.get("direction")
        else:
            require(overlap <= 0, "TRACK_OVERLAP", "Visual overlap requires a transition on this track", path)
    require(not refs, "TRANSITION_REFERENCE", "Transition must point to adjacent items on this track", path)


def compile_sequences(tl, project, state):
    seen = set()
    parsed = {}
    definitions = {}
    item_ids = set()
    for data in tl.plan.get("sequences", []):
        key = data["sequence_id"]
        unique(key, seen, "/sequences")
        definitions[key] = data

    def resolve(key, path, ancestors=()):
        require(key in definitions, "UNKNOWN_SEQUENCE", f"Sequence is not defined: {key}", path)
        require(key not in ancestors, "SEQUENCE_CYCLE", f"Sequence references itself through {key}", path)
        require(len(ancestors) < 3, "SEQUENCE_DEPTH", "Nesting exceeds three sequences", path)
        if key in parsed:
            return parsed[key]
        definition = definitions[key]
        canvas = definition["canvas"]
        w, h = canvas["width"], canvas["height"]
        require(w % 2 == h % 2 == 0 and w*h <= 8294400, "SEQUENCE_CANVAS", "Use an even canvas within pixel budget", path)
        output = {**tl.output, "width": w, "height": h, "background": canvas.get("background", "#000000")}
        child = Timeline({"composition": definition["composition"]}, output, Fraction(0),
                         sequence_id=key, alpha_mode=canvas["alpha_mode"])
        compile_composition(child, project, state, item_ids,
                            lambda reference, where: resolve(reference, where, (*ancestors, key)))
        parsed[key] = child
        return child

    compile_composition(tl, project, state, item_ids, resolve)
    for key in definitions:
        resolve(key, "/sequences")
    require(len(item_ids) <= MAX_ITEMS, "PLAN_LIMIT", "Root and sequence definitions exceed the item limit")
    def expand(node, depth=0):
        require(depth <= 3, "SEQUENCE_DEPTH", "Nesting exceeds three sequences", "/sequences")
        result = 0
        for track in [*node.video, *node.audio]:
            for item in track.items:
                result += 1
                if item.sequence:
                    result += expand(item.sequence, depth + 1)
                require(result <= 1800, "SEQUENCE_EXPANSION", "Expanded graph exceeds 1800 items", "/sequences")
        return result
    for node in [tl, *parsed.values()]:
        expand(node)


def delivery_checks(tl):
    delivery = tl.plan.get("delivery", {})
    ids = set()
    times = [chapter["start_ms"] for chapter in delivery.get("chapters", [])]
    require(not times or times[0] == 0 and times == sorted(set(times)) and times[-1] < tl.duration,
            "CHAPTER_ORDER", "Chapters start at zero and strictly increase within OUTPUT", "/delivery/chapters")
    text = {item.id: item for track in tl.video for item in track.items
            if item.type == "text" and not item.options.get("legacy_overlay")}
    for spec in delivery.get("subtitles", []):
        unique(spec["artifact_id"], ids, "/delivery/subtitles")
        refs = spec["item_ids"]
        require(len(set(refs)) == len(refs) and set(refs) <= text.keys() and all("content" in text[ref].options["text"] for ref in refs), "SUBTITLE_ITEM",
                "Subtitle output requires distinct root text items with content", "/delivery/subtitles")
        items = sorted((text[ref] for ref in refs), key=lambda item: item.start)
        require(all(a.end <= b.start for a, b in zip(items, items[1:])), "SUBTITLE_OVERLAP",
                "Subtitle time ranges overlap", "/delivery/subtitles")
    for spec in delivery.get("stills", []):
        unique(spec["artifact_id"], ids, "/delivery/stills")
        require(spec["timestamp_ms"] < tl.duration, "STILL_BOUNDS", "Still must be inside OUTPUT", "/delivery/stills")
    for spec in delivery.get("stems", []):
        unique(spec["artifact_id"], ids, "/delivery/stems")
        refs = spec["bus_ids"]
        require(len(set(refs)) == len(refs) and set(refs) <= tl.buses.keys(), "STEM_BUS",
                "Stems require distinct declared buses and exclude the implicit master", "/delivery/stems")


def compile_plan(project, plan):
    validate_doc(plan, "edit_plan")
    state = project.bind(plan)
    plan_id = identifier(plan["plan_id"])
    revisions = project.root / "plans"
    revision = revisions / (plan_id + ".json")
    if revision.exists():
        require(digest(read_json(revision)) == digest(plan), "IMMUTABLE_PLAN",
                "Use a new plan_id and set parent_plan_id for a revision", "/plan_id")
    if "parent_plan_id" in plan:
        parent = identifier(plan["parent_plan_id"])
        require(parent != plan_id and (revisions / (parent + ".json")).is_file(),
                "UNKNOWN_PARENT", "parent_plan_id must name a saved prior revision", "/parent_plan_id")
    tl = Timeline(plan, {**DEFAULT_OUTPUT, **plan["output"]}, Fraction(0))
    out = tl.output
    w, h = out["width"], out["height"]
    require(w % 2 == h % 2 == 0 and w * h <= 8294400, "OUTPUT_SIZE", "Use even dimensions within pixel budget", "/output")
    require(1 <= tl.fps <= 60, "OUTPUT_FPS", "FPS must be between 1 and 60", "/output")
    if "composition" in plan:
        compile_sequences(tl, project, state)
    else:
        require("sequences" not in plan, "SEQUENCE_UNUSED", "Sequences require composition format", "/sequences")
        compile_legacy(tl, project, state)
    master = plan.get("master_audio", {})
    if master.get("peak_strategy") == "limit":
        require(master.get("normalization", "two_pass") == "two_pass" and master.get("limiter", True),
                "MASTER_STRATEGY", "peak_strategy=limit requires two_pass and limiter", "/master_audio")
        missing = set(PEAK_LIMIT_FILTERS) - set(hardware()["filters"])
        require(not missing, "FILTER_UNAVAILABLE", f"FFmpeg needs {', '.join(sorted(missing))}", "/master_audio")
    count = sum(len(track.items) for track in [*tl.video, *tl.audio])
    require(0 < tl.duration <= MAX_DURATION and count <= 2 * MAX_ITEMS, "PLAN_LIMIT",
            "Output duration or item count exceeds the profile limit")
    if "composition" in plan:
        require(count <= MAX_ITEMS, "PLAN_LIMIT", "Composition exceeds item limit")
    for track in tl.video:
        for item in track.items:
            require(tl.frame(item.start) < tl.frame(item.end), "SUBFRAME_ITEM",
                    f"Visual element {item.id} occupies no output frame")
    goal = plan.get("target_duration_ms")
    if goal:
        require(goal["min"] <= goal["max"], "TARGET_RANGE", "min exceeds max", "/target_duration_ms")
        if not goal["min"] <= tl.duration <= goal["max"]:
            tl.warn("TARGET_DURATION", "Compiled duration is outside the editorial target", "/target_duration_ms")
    delivery_checks(tl)
    return tl
