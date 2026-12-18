from pathlib import Path

from . import __version__
from .common import CutonautError, pointer, read_json, write_json


VERSIONS = ("1.0", "1.1", "1.2")
SCHEMA_DIR = Path(__file__).with_name("schemas")
MAX_DURATION = 4 * 60 * 60 * 1000
MAX_ITEMS = 500
MAX_TRACKS = 12
MAX_KEYS = 32
INTERPOLATION = ("linear", "step", "ease_in", "ease_out", "ease_in_out")


def enum(*values):
    return {"enum": list(values)}


def const(value):
    return {"const": value}


def num(lo, hi, *, integer=False, default=None, unit=None):
    schema = {"type": "integer" if integer else "number", "minimum": lo, "maximum": hi}
    if default is not None:
        schema["default"] = default
    if unit:
        schema["description"] = unit
    return schema


def string(limit, minimum=1):
    return {"type": "string", "minLength": minimum, "maxLength": limit}


def arr(items, limit=MAX_ITEMS, minimum=0):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": limit}


def obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def one(*schemas):
    return {"oneOf": list(schemas)}


ID = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,80}$"}
MS = num(0, MAX_DURATION, integer=True, unit="ms")
SPAN = num(1, MAX_DURATION, integer=True, unit="ms")
INDEX = num(0, 255, integer=True)
BOOL = {"type": "boolean"}
RGB = {"type": "string", "pattern": "^#[A-Fa-f0-9]{6}$"}
UNIT = num(0, 1)
ANY_OBJECT = {"type": "object"}
INTERVAL = {"start_ms": MS, "end_ms": SPAN}
GAIN = num(-96, 12, unit="dB")

CAPTION = {
    "text": string(500), "x": UNIT, "y": UNIT, "anchor": enum("center", "top_left", "bottom_center"),
    "font_id": const("default"), "size_rel": num(.015, .15), "color": RGB, "outline_color": RGB,
    "outline_rel": num(0, .01), "opacity": UNIT, "max_width_rel": num(.1, 1),
}
IMAGE = {"asset_id": ID, "x": UNIT, "y": UNIT, "anchor": CAPTION["anchor"],
         "width_rel": num(.01, 1), "opacity": UNIT}
COLOR = {"brightness": num(-.2, .2, default=0), "contrast": num(.5, 2, default=1),
         "saturation": num(0, 2, default=1)}
CROP = {"x": UNIT, "y": UNIT, "w": num(.001, 1), "h": num(.001, 1)}
BASIC_VIDEO = {
    "crop": (CROP, tuple(CROP)),
    "color": (COLOR, ()),
    "zoom": ({"from_scale": num(1, 3), "to_scale": num(1, 3), "cx": UNIT, "cy": UNIT,
              "easing": enum("linear", "ease_in_out")}, ("from_scale", "to_scale")),
    "fade_video": ({"from_opacity": UNIT, "to_opacity": UNIT}, ("from_opacity", "to_opacity")),
    "blur_region": ({**CROP, "intensity": num(1, 100)}, (*CROP, "intensity")),
    "caption": (CAPTION, ("text",)),
    "image_overlay": (IMAGE, ("asset_id", "width_rel")),
}
FREQUENCY = num(20, 18000, unit="Hz")
AUDIO_FX = {
    "gain": ({"db": num(-60, 12, unit="dB")}, ("db",)),
    "mute": ({}, ()),
    "gain_ramp": ({"from_db": num(-60, 12), "to_db": num(-60, 12)}, ("from_db", "to_db")),
    "fade_audio": ({"direction": enum("in", "out"), "curve": enum("linear", "equal_power")}, ("direction",)),
    "highpass": ({"frequency_hz": FREQUENCY}, ("frequency_hz",)),
    "lowpass": ({"frequency_hz": FREQUENCY}, ("frequency_hz",)),
    "eq_band": ({"frequency_hz": FREQUENCY, "gain_db": num(-12, 12), "q": num(.3, 10)},
                ("frequency_hz", "gain_db", "q")),
    "compressor": ({"threshold_dbfs": num(-60, 0), "ratio": num(1, 12), "attack_ms": num(1, 200),
                    "release_ms": num(20, 2000), "makeup_db": num(0, 12)},
                   ("threshold_dbfs", "ratio", "attack_ms", "release_ms")),
    "denoise": ({"strength": UNIT, "mode": const("light")}, ("strength", "mode")),
    "delay": ({"delay_ms": num(20, 1500, integer=True), "feedback": num(0, .6), "mix": num(0, .7)},
              ("delay_ms", "feedback", "mix")),
    "reverb": ({"room": UNIT, "mix": num(0, .5), "damping": UNIT}, ("room", "mix", "damping")),
    "pitch_shift": ({"semitones": num(-12, 12), "preserve_duration": const(True)},
                    ("semitones", "preserve_duration")),
}
ENVELOPES = {"gain", "gain_ramp", "mute", "fade_audio"}
LEGACY_AUDIO = {key: value for key, value in AUDIO_FX.items()
                if key not in {"delay", "reverb", "pitch_shift"}}
VIDEO_FX = {"color": ({**COLOR, "gamma": num(.5, 2, default=1)}, ()),
            "blur": ({"radius_rel": num(0, .1)}, ("radius_rel",))}
DIRECTIONAL = {"angle_deg": num(-360, 360), "length_rel": num(0, .2)}
POST_FX = {"blur", "directional_blur"}
VISUAL_FILTERS = {"blur": ("gblur",), "directional_blur": ("geq",),
                  "exposure": ("exposure",), "lut3d": ("lut3d",),
                  "blend_modes": ("maskedmerge", "alphamerge", "blend")}
PEAK_LIMIT_FILTERS = ("alimiter", "loudnorm")
MASK_PARAMS = {**CROP, "feather_rel": num(0, .2, default=0)}
MASK = obj({"mask_id": ID, "type": enum("rect", "ellipse"), "space": enum("element", "canvas"),
            "invert": BOOL, **MASK_PARAMS}, ("mask_id", "type", "space", *CROP))
BLEND_MODES = ("normal", "multiply", "screen", "add", "overlay")
TRANSITIONS = ("crossfade", "wipe", "slide", "push")
DIRECTIONS = ("left_to_right", "right_to_left", "top_to_bottom", "bottom_to_top")
GRADE_FX = {"color": VIDEO_FX["color"], "exposure": ({"ev": num(-3, 3)}, ("ev",)),
            "lut3d": ({"lut_asset_id": ID, "mix": UNIT}, ("lut_asset_id",))}
POINT = obj({"x": num(-2, 3), "y": num(-2, 3)}, ("x", "y"))
VIDEO_12 = {**VIDEO_FX, **GRADE_FX, "corner_pin": ({"corners": arr(POINT, 4, 4)}, ("corners",)),
            "directional_blur": (DIRECTIONAL, tuple(DIRECTIONAL))}
EFFECT_ANIM = {kind: {k: v for k, v in params.items() if v.get("type") == "number"}
               for kind, (params, _) in VIDEO_12.items()}
COUNTER_VALUE = num(-10**9, 10**9)
COUNTER = obj({"value": COUNTER_VALUE, "decimals": num(0, 3, integer=True), "prefix": string(64, 0),
               "suffix": string(64, 0), "grouping": BOOL}, ("value",))
CHAR_RANGE = {key: num(0, 1000, integer=True) for key in ("start_char", "end_char")}
TEXT_STYLE = {"font_id": const("default"), "size_rel": num(.015, .2), "color": RGB,
              "align": enum("left", "center", "right"), "outline_color": RGB, "outline_rel": num(0, .01)}
TEXT_CONTENT = obj({**TEXT_STYLE, "content": string(1000), "reveal_fraction": UNIT,
                    "spans": arr(obj({**CHAR_RANGE, "color": RGB, "size_scale": num(.25, 4), "bold": BOOL},
                                     CHAR_RANGE), 64),
                    "highlights": arr(obj({**CHAR_RANGE, **INTERVAL, "color": RGB},
                                          (*CHAR_RANGE, *INTERVAL, "color")), 128)}, ("content",))
TRANSFORM = {
    "x": num(-2, 3, default=.5), "y": num(-2, 3, default=.5),
    "width_rel": num(.001, 4), "height_rel": num(.001, 4),
    "scale_x": num(.01, 10, default=1), "scale_y": num(.01, 10, default=1),
    "anchor_x": UNIT, "anchor_y": UNIT, "rotation_deg": num(-3600, 3600, unit="degrees"),
    "flip_x": BOOL, "flip_y": BOOL,
}
VIDEO_ANIM = {"opacity": UNIT, **{f"transform.{key}": TRANSFORM[key] for key in
                                ("x", "y", "rotation_deg", "width_rel", "height_rel", "scale_x", "scale_y")},
              **{f"crop.{key}": rule for key, rule in CROP.items()}}


def scoped_paths(prefix, params):
    return {f"^{prefix}\\.[A-Za-z0-9_-]{{1,80}}\\.{key}$": rule for key, rule in params.items()}


def effect_paths(ops):
    return scoped_paths("effects", {key: rule for kind in ops for key, rule in EFFECT_ANIM[kind].items()})


def text_animation(version):
    return {"text.size_rel": TEXT_STYLE["size_rel"], "text.reveal_fraction": UNIT,
            **({"text.counter.value": COUNTER_VALUE} if version == "1.2" else {})}
AUDIO_ANIM = {"audio.gain_db": GAIN, "audio.pan": num(-1, 1)}


def keys(value):
    return arr(obj({"offset_ms": MS, "value": value, "interpolation": enum(*INTERPOLATION)},
                   ("offset_ms", "value")), MAX_KEYS, 1)


def animations(properties, patterns=None):
    variants = [obj({"property": const(key), "keyframes": keys(rule)}, ("property", "keyframes"))
                for key, rule in properties.items()]
    variants.extend(obj({"property": {"type": "string", "pattern": pattern}, "keyframes": keys(rule)},
                        ("property", "keyframes")) for pattern, rule in (patterns or {}).items())
    return arr(one(*variants), 128 if patterns else len(properties))


def commands(ops, *, layered=False, extended=False, spatial_masks=False):
    variants = []
    for kind, (params, required) in ops.items():
        if layered:
            mask = {"mask": MASK} if spatial_masks and kind in (*POST_FX, *GRADE_FX) else {}
            variants.append(obj({"effect_id": ID, "type": const(kind), **INTERVAL, **mask,
                                 "params": obj(params, required)}, ("effect_id", "type", "params")))
        else:
            fields = dict(params)
            if extended and kind in {"caption", "image_overlay"}:
                fields["opacity_keyframes"] = keys(UNIT)
            variants.append(obj({"command_id": ID, "type": const(kind), **INTERVAL, **fields},
                                ("command_id", "type", *INTERVAL, *required)))
    return arr(one(*variants), 40)


def media_items(version, video):
    rate = num(-4, 4)
    segments = [obj({"mode": const("rate"), "duration_ms": SPAN, "rate": rate}, ("mode", "duration_ms", "rate"))]
    if video:
        segments += [obj({"mode": const("hold"), "duration_ms": SPAN}, ("mode", "duration_ms")),
                     obj({"mode": const("ramp"), "duration_ms": SPAN, "from_rate": rate, "to_rate": rate},
                         ("mode", "duration_ms", "from_rate", "to_rate"))]
    retime = obj({"source_start_ms": MS, "segments": arr(one(*segments), 32, 1)}, ("source_start_ms", "segments"))
    base = {"item_id": ID, "start_ms": MS, "duration_ms": SPAN, "label": string(300), "note": string(1000)}
    required = ("item_id", "type", "start_ms", "duration_ms")
    reference = {"source_id": ID, "asset_id": ID, "stream_index": INDEX, "retime": retime}
    exactly_one = {"oneOf": [{"required": ["source_id"]}, {"required": ["asset_id"]}]}
    if video:
        ops = VIDEO_12 if version == "1.2" else VIDEO_FX
        visual = {**base, "fit": enum("contain", "cover"), "crop": obj(CROP, CROP),
                  "transform": obj(TRANSFORM), "opacity": UNIT, "blend_mode": enum(*BLEND_MODES),
                  "effects": commands(ops, layered=True, spatial_masks=True),
                  "animations": {"$ref": f"#/$defs/visual_curves_{version}"}, "masks": arr(MASK, 4)}
        text = (one(TEXT_CONTENT, obj({**TEXT_STYLE, "counter": COUNTER}, ("counter",)))
                if version == "1.2" else TEXT_CONTENT)
        text_visual = {**visual, "animations": {"$ref": f"#/$defs/text_curves_{version}"}}
        variants = [
            {**obj({**visual, **reference, "type": const("video")}, (*required, "retime", "stream_index")),
             **exactly_one},
            obj({**visual, "asset_id": ID, "type": const("image")}, (*required, "asset_id")),
            obj({**visual, "type": const("solid"), "color": RGB}, (*required, "color")),
            obj({**text_visual, "type": const("text"), "text": text}, (*required, "text")),
        ]
        if version == "1.2":
            variants.append(obj({**base, "type": const("adjustment"), "opacity": UNIT,
                                 "effects": commands(GRADE_FX, layered=True),
                                 "animations": animations({"opacity": UNIT}, effect_paths(GRADE_FX))},
                                (*required, "effects")))
            variants.append(obj({**visual, "type": const("sequence_video"), "sequence_id": ID, "retime": retime},
                                (*required, "sequence_id", "retime")))
    else:
        audio = {**base, "audio": obj({"gain_db": GAIN, "pan": num(-1, 1)}),
                 "effects": commands(AUDIO_FX, layered=True), "animations": animations(AUDIO_ANIM)}
        if version == "1.2":
            reference["tail_ms"] = num(0, 10000, integer=True, unit="ms")
        variants = [
            {**obj({**audio, **reference, "type": const("audio"), "pitch_mode": enum("preserve", "follow_rate"),
                    "role": enum("speech", "music", "sfx", "ambience", "mix")},
                   (*required, "retime", "stream_index")), **exactly_one},
            obj({**audio, "type": const("tone"), "frequency_hz": num(20, 4000), "waveform": const("sine")},
                (*required, "frequency_hz", "waveform")),
        ]
        if version == "1.2":
            variants.append(obj({**audio, "type": const("sequence_audio"), "sequence_id": ID,
                                 "retime": retime, "pitch_mode": const("preserve"), "tail_ms": reference["tail_ms"]},
                                (*required, "sequence_id", "retime")))
    return arr(one(*variants))


def header(kind):
    return {"kind": const(kind), "protocol_version": enum(*VERSIONS), "project_id": ID, "analysis_id": ID}


def visual_curve_definitions(version):
    if version == "1.0":
        return {}
    patterns = {**effect_paths(VIDEO_12 if version == "1.2" else VIDEO_FX), **scoped_paths("masks", MASK_PARAMS)}
    return {f"visual_curves_{version}": animations(VIDEO_ANIM, patterns),
            f"text_curves_{version}": animations({**VIDEO_ANIM, **text_animation(version)}, patterns)}


def edit_version(version, *, standalone=True):
    extended = version != "1.0"
    clip = obj({"clip_id": ID, "source_id": ID, "in_ms": MS, "out_ms": SPAN,
                "speed": num(.5, 2, default=1), "audio_streams": arr(INDEX, 8),
                "fit": enum("contain", "cover"), "label": string(300), "reason": string(1000),
                "transition_in": one(obj({"type": const("cut")}, ("type",)),
                                     obj({"type": const("crossfade"), "duration_ms": num(50, 3000, integer=True),
                                          "audio_curve": enum("equal_power", "linear")}, ("type", "duration_ms"))),
                "video_effects": commands(BASIC_VIDEO, extended=extended),
                "audio_effects": commands(LEGACY_AUDIO)}, ("clip_id", "source_id", "in_ms", "out_ms"))
    out = obj({"width": num(320, 3840, integer=True, default=1920), "height": num(320, 3840, integer=True, default=1080),
               "fps_num": num(1, 120000, integer=True, default=30), "fps_den": num(1, 120000, integer=True, default=1),
               "container": const("mp4"), "video_codec": const("h264"), "quality": enum("review", "standard", "high"),
               "audio_codec": const("aac"), "audio_sample_rate_hz": enum(44100, 48000),
               "audio_channels": enum(1, 2), "background": RGB})
    master = obj({"leveling": const("off"), "normalization": enum("off", "two_pass"), "limiter": BOOL,
                  "target_lufs": num(-24, -12, default=-16, unit="LUFS"),
                  "true_peak_limit_dbtp": num(-6, -1, default=-1.5, unit="dBTP"),
                  "max_master_gain_db": num(0, 12, default=6, unit="dB")})
    if version == "1.2":
        clip["properties"]["stream_gains"] = arr(obj({"stream_index": INDEX, "gain_db": GAIN},
                                                     ("stream_index", "gain_db")), 8, 1)
        master["properties"]["peak_strategy"] = enum("preserve", "limit")
    bed = obj({"clip_id": ID, "asset_id": ID, "in_ms": MS, "out_ms": SPAN, "start_ms": MS,
               "gain_db": num(-60, 12, default=-18), "fade_in_ms": MS, "fade_out_ms": MS, "loop": const(False)},
              ("clip_id", "asset_id", "in_ms", "out_ms", "start_ms"))
    fields = {**header("edit_plan"), "protocol_version": const(version), "plan_id": ID, "parent_plan_id": ID,
              "title": string(300), "intent": string(1000), "output": out, "master_audio": master,
              "target_duration_ms": obj({"min": SPAN, "max": SPAN}, ("min", "max")),
              "timeline": arr(clip, MAX_ITEMS, 1), "audio_bed": arr(bed),
              "overlays": commands({key: BASIC_VIDEO[key] for key in ("caption", "image_overlay")},
                                   extended=extended)}
    formats = [{"required": ["timeline"], "not": {"required": ["composition"]}}]
    if extended:
        mix = {"gain_db": GAIN}
        if version == "1.2":
            mix["animations"] = animations({"gain_db": GAIN})
        duck = obj({"trigger_bus_id": ID, "threshold_dbfs": num(-80, -1), "attenuation_db": num(-30, 0),
                    "attack_ms": num(10, 1000), "release_ms": num(20, 3000)},
                   ("trigger_bus_id", "threshold_dbfs", "attenuation_db", "attack_ms", "release_ms"))
        audio_tracks = obj({"track_id": ID, "items": media_items(version, False), "bus_id": ID, **mix},
                           ("track_id", "items"))
        transition_fields = {"from_item_id": ID, "to_item_id": ID,
                             "duration_ms": num(50, 3000, integer=True), "easing": enum(*INTERPOLATION)}
        transition = one(obj({**transition_fields, "type": const("crossfade")}, ("from_item_id", "to_item_id", "type", "duration_ms")),
                         obj({**transition_fields, "type": enum(*TRANSITIONS[1:]), "direction": enum(*DIRECTIONS)},
                             ("from_item_id", "to_item_id", "type", "duration_ms", "direction")))
        video_tracks = obj({"track_id": ID, "items": media_items(version, True), "transitions": arr(transition)},
                           ("track_id", "items"))
        bus = obj({"bus_id": ID, **mix, "ducking": duck}, ("bus_id",))
        fields["composition"] = obj({"duration_ms": SPAN, "video_tracks": arr(video_tracks, MAX_TRACKS),
                                     "audio_tracks": arr(audio_tracks, MAX_TRACKS), "audio_buses": arr(bus, 8)},
                                    ("duration_ms", "video_tracks", "audio_tracks"))
        formats.append({"required": ["composition"],
                        "not": {"anyOf": [{"required": [key]} for key in ("overlays", "audio_bed")]}})
    if version == "1.2":
        dim = num(16, 3840, integer=True)
        canvas = one(obj({"width": dim, "height": dim, "alpha_mode": const("opaque"), "background": RGB},
                         ("width", "height", "alpha_mode", "background")),
                     obj({"width": dim, "height": dim, "alpha_mode": const("transparent")},
                         ("width", "height", "alpha_mode")))
        fields["sequences"] = arr(obj({"sequence_id": ID, "canvas": canvas, "composition": fields["composition"]},
                                      ("sequence_id", "canvas", "composition")), 16, 1)
        fields["delivery"] = obj({
            "chapters": arr(obj({"start_ms": MS, "title": string(120)}, ("start_ms", "title")), 100, 1),
            "subtitles": arr(obj({"artifact_id": ID, "format": enum("srt", "vtt"), "item_ids": arr(ID, 500, 1)},
                                 ("artifact_id", "format", "item_ids")), 10),
            "stills": arr(obj({"artifact_id": ID, "timestamp_ms": MS, "format": enum("png", "jpg")},
                             ("artifact_id", "timestamp_ms", "format")), 30),
            "stems": arr(obj({"artifact_id": ID, "bus_ids": arr(ID, 8, 1), "format": const("wav")},
                             ("artifact_id", "bus_ids", "format")), 8),
        })
    return {**obj(fields, (*header("edit_plan"), "plan_id", "output")), "oneOf": formats,
            **({"$defs": visual_curve_definitions(version)} if standalone else {})}


EVIDENCE = {
    "word_transcript": ({"stream_index": INDEX}, ("stream_index",)),
    "transcript_comparison": ({"stream_index": INDEX}, ("stream_index",)),
    "audio_events": ({"stream_index": INDEX}, ("stream_index",)),
    "audio_metrics": ({"stream_index": INDEX}, ("stream_index",)),
    "event_list": ({"stream_index": INDEX}, ()),
    "visual_metrics": ({"video_stream_index": INDEX, "representatives": num(1, 24, integer=True)}, ()),
    "adaptive_contact_sheet": ({"video_stream_index": INDEX, "max_frames": num(1, 24, integer=True)}, ("max_frames",)),
    "frame": ({}, ()),
    "contact_sheet": ({"step_ms": num(20, 30000, integer=True)}, ("step_ms",)),
    "audio_excerpt": ({"stream_index": INDEX, "preset": const("review_audio")}, ("stream_index",)),
    "video_excerpt": ({"preset": enum("review_360p", "review_720p"), "stream_index": INDEX}, ()),
}


def exchange_schema(kind):
    fields = header(kind)
    if kind == "evidence_request":
        variants = [obj({"id": ID, "type": const(key), "source_id": ID, **INTERVAL, **params},
                        ("id", "type", "source_id", *INTERVAL, *required))
                    for key, (params, required) in EVIDENCE.items()]
        variants.append(obj({"id": ID, "type": const("output_review"), **INTERVAL,
                             "card_ids": arr(ID, 20)}, ("id", "type", *INTERVAL)))
        return obj({**fields, "request_id": ID, "detail": enum("local", "exact"), "plan_id": ID,
                    "items": arr(one(*variants), 20, 1)},
                   ("kind", "protocol_version", "project_id", "request_id", "items"))
    if kind == "event_card":
        del fields["analysis_id"]
        uncertainty = enum("low", "medium", "high", "unknown")
        evidence_ref = obj({"request_id": ID, "item_id": ID}, ("request_id", "item_id"))
        annotation = obj({"kind": enum("action", "utterance", "visual_change", "outcome", "reaction",
                                      "context", "other"),
                          "text": string(500), "uncertainty": uncertainty},
                         ("kind", "text", "uncertainty"))
        link = obj({"card_id": ID, "relation": enum("precedes", "context_for", "response_to", "result_of",
                                                   "related_to"),
                    "uncertainty": uncertainty, "note": string(250)},
                   ("card_id", "relation", "uncertainty"))
        extra = {"card_id": ID, "revision": num(0, 2**31 - 1, integer=True), "source_id": ID,
                 "time_space": const("SOURCE"), **INTERVAL, "title": string(120),
                 "evidence": arr(evidence_ref, 20), "annotations": arr(annotation, 12), "links": arr(link, 20)}
        return obj({**fields, **extra}, ("kind", "protocol_version", "project_id", "card_id", "source_id",
                                       "time_space", *INTERVAL, "title"))
    if kind == "capabilities":
        del fields["analysis_id"]
        extra = {"engine_version": string(30), "supported_protocol_versions": arr(enum(*VERSIONS), 3, 1),
                 "features": ANY_OBJECT, "limitations": ANY_OBJECT, "hardware": ANY_OBJECT,
                 "assets": arr(ANY_OBJECT), "fonts": arr(ANY_OBJECT), "edit_plan_schema": ANY_OBJECT}
        return obj({**fields, **extra}, ("kind", "protocol_version", *extra))
    if kind == "analysis_manifest":
        source = obj({"source_id": ID, "label": string(300), "duration_ms": SPAN,
                      "fingerprint": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
                      "video": one(ANY_OBJECT, const(None)), "audio": arr(ANY_OBJECT, 32),
                      "format": string(100), "start_seconds": string(100)},
                     ("source_id", "label", "duration_ms", "fingerprint", "video", "audio"))
        part = obj({"part_id": ID, "source_id": ID, **INTERVAL, "file": string(150),
                    "bytes": num(0, 2**31, integer=True)}, ("part_id", "source_id", *INTERVAL, "file", "bytes"))
        extra = {"sources": arr(source), "features": ANY_OBJECT, "review_parts": arr(part, 10000)}
    elif kind == "evidence_response":
        item = obj({"id": ID, "source_id": ID, **INTERVAL, "time_space": const("SOURCE"),
                    "status": enum("ready", "partial", "refused", "failed"), "files": arr(string(150), 61),
                    "warnings": arr(string(1000), 20), "metadata": ANY_OBJECT},
                   ("id", "source_id", *INTERVAL, "status", "files", "time_space"))
        output_item = obj({"id": ID, **INTERVAL, "time_space": const("OUTPUT"),
                           "status": enum("ready", "partial", "refused", "failed"),
                           "files": arr(string(150), 5), "warnings": arr(string(1000), 20),
                           "metadata": ANY_OBJECT}, ("id", *INTERVAL, "status", "files", "time_space"))
        extra = {"request_id": ID, "items": arr(one(item, output_item), 20, 1)}
        return obj({**fields, **extra, "detail": enum("local", "exact"), "plan_id": ID},
                   ("kind", "protocol_version", "project_id", *extra))
    else:
        extra = {"plan_id": ID, "engine_version": string(30), "status": enum("success", "warning", "failed", "cancelled"),
                 "output_duration_ms": one(SPAN, const(None)), "timeline": arr(ANY_OBJECT, 3000),
                 "audio_metrics": ANY_OBJECT, "diagnostics": arr(ANY_OBJECT, 3000),
                 "profile": ANY_OBJECT, "timings": ANY_OBJECT, "artifacts": arr(ANY_OBJECT, 150),
                 "fingerprint": string(100), "render_id": ID, "cache": ANY_OBJECT}
        return obj({**fields, **extra}, (*fields, "plan_id", "engine_version", "status",
                                         "output_duration_ms", "timeline", "audio_metrics", "diagnostics"))
    return obj({**fields, **extra}, (*fields, *extra))


KINDS = ("analysis_manifest", "capabilities", "evidence_request", "evidence_response", "edit_plan", "render_report", "event_card")


def generate_schemas():
    for kind in KINDS:
        if kind == "edit_plan":
            definitions = {key: rule for version in VERSIONS
                           for key, rule in visual_curve_definitions(version).items()}
            body = {**one(*(edit_version(version, standalone=False) for version in VERSIONS)), "$defs": definitions}
        else:
            body = exchange_schema(kind)
        name = kind.replace("_", "-")
        write_json(SCHEMA_DIR / f"{name}.schema.json",
                   {"$schema": "https://json-schema.org/draft/2020-12/schema",
                    "$id": f"https://cutonaut.local/schemas/{name}.schema.json",
                    "title": f"Cutonaut Edit Protocol (CEP) · {kind}", **body})


def schema_for(kind):
    return read_json(SCHEMA_DIR / (kind.replace("_", "-") + ".schema.json"))


def validate_doc(doc, kind):
    from jsonschema import Draft202012Validator

    if not isinstance(doc, dict) or doc.get("kind") != kind:
        raise CutonautError("DOCUMENT_KIND", f"Expected {kind}", "/kind")
    version = doc.get("protocol_version")
    if version not in VERSIONS:
        raise CutonautError("UNSUPPORTED_VERSION", f"Supported versions: {', '.join(VERSIONS)}", "/protocol_version")
    schema = schema_for(kind)
    if kind == "edit_plan":
        schema = {**schema["oneOf"][VERSIONS.index(version)], "$defs": schema["$defs"]}
    error = next(Draft202012Validator(schema).iter_errors(doc), None)
    if error is None:
        return
    while error.validator == "oneOf" and isinstance(error.instance, dict) and "type" in error.instance:
        variants = [branch.get("properties", {}).get("type", {}).get("const") for branch in error.validator_value]
        if not any(variants):
            break
        kind_name = error.instance["type"]
        if kind_name not in variants:
            raise CutonautError("UNSUPPORTED_OPERATION", f"Unsupported type: {kind_name!r}",
                            pointer([*error.absolute_path, "type"]))
        selected = variants.index(kind_name)
        next_error = next((item for item in error.context if item.schema_path[0] == selected
                           and list(item.absolute_path) != [*error.absolute_path, "type"]), None)
        if next_error is None:
            break
        error = next_error
    raise CutonautError("SCHEMA_INVALID", error.message[:600], pointer(error.absolute_path))


def capabilities(machine, project=None):
    filters = set(machine["filters"])
    visual_effects = [kind for kind in VIDEO_12 if filters.issuperset(VISUAL_FILTERS.get(kind, ()))]
    return {
        "kind": "capabilities", "protocol_version": "1.2", "engine_version": __version__,
        "supported_protocol_versions": list(VERSIONS),
        **({"project_id": project.id} if project else {}),
        "features": {
            "benchmark": {"command": "benchmark run", "comparison": "benchmark compare", "suite_version": 1,
                          "fixtures": ["synthetic", "private_local"], "encoders": ["cpu", "nvenc"],
                          "optional_asr_devices": ["cpu", "cuda"], "technical_checks": "synthetic_oracles"},
            "tts": {"command": "tts", "backend": "piper", "device": "cpu", "optional_extra": "tts",
                    "voice_discovery": "tts voices", "readiness": "tts doctor --test",
                    "format": "pcm_s16le_wav", "registered_kind": "audio", "download_requires_flag": True},
            "cep_catalog": {"command": "catalog", "default_protocol": VERSIONS[-1],
                            "schema_fragments": True, "local_filter_check": "--check"},
            "editing_guide": {"command": "guide topics", "languages": ["en", "ru"],
                              "example": "sound-bridge"},
            "video_effects": list(BASIC_VIDEO),
            "audio_effects": [fx for fx in LEGACY_AUDIO if fx != "denoise" or "afftdn" in filters],
            "overlays": ["caption", "image_overlay"], "audio_bed": True,
            "performance_profile": {"flag": "--profile", "clock": "wall",
                                    "stage_calls": True, "actual_backends": True,
                                    "process_peak_rss": True, "optional_cuda_asr_vram_sample": True},
            "analytics_cache": {"command": "cache", "groups": ["visual", "audio", "asr", "frames", "local",
                                                                  "validation", "metrics"], "project_local": True},
            "audio_survey": {"command": "survey-audio", "samples_per_stream": 5, "max_sample_ms": 5000,
                             "optional_local_asr": True, "advisory_only": True},
            "transitions": ["cut", "crossfade"], "evidence": list(EVIDENCE),
            "semantic_zoom": {"global": {"command": "export", "index": "overview_file",
                                         "optional_media_flag": "--allow-media"},
                              "local": {"command": "evidence", "detail": "local"},
                              "exact": {"command": "evidence", "detail": "exact",
                                        "audio_window_ms": 20, "minimum_pause_ms": 80,
                                        "visual_changes": "native_frame_scene_heuristic"}},
            "adaptive_asr": {"global_command": "analyze", "evidence_type": "transcript_comparison",
                             "requires_baseline_analysis_id": True, "local_model_flag": "--model",
                             "language_flag": "--language", "vocabulary_hint_flag": "--prompt",
                             "one_model_per_batch": True, "confidence_calibrated": False},
            "audio_event_review": {
                "evidence_type": "audio_events", "cache_group": "audio",
                "measures": ["quiet_span", "level_change", "near_full_scale", "spectral_balance_change"],
                "optional_baseline_cue": "asr_review",
                "unavailable": ["laughter", "shout", "interruption", "overlapping_speech", "diarization",
                                "background_separation", "emotions"]},
            "visual_review": {"global_flag": "--visual-review", "evidence_type": "visual_metrics",
                              "sheet_type": "adaptive_contact_sheet", "cache_group": "visual",
                              "local_sample_spacing_ms_at_least": 250, "exact_native_frames": True,
                              "measurements": ["luma_difference", "black_fraction", "identical_to_previous"],
                              "ocr": False, "embeddings": False},
            "event_cards": {"command": "event-card", "actions": ["save", "get", "list"], "schema": "event-card",
                            "requires_analysis": False, "time_space": "SOURCE", "evidence_references": "request_id/item_id",
                            "uses_revision_check": True, "agent_supplied_annotations": True},
            "preview_comparison": {"command": "preview-batch", "variants": [2, 8],
                                   "max_range_ms": 60000, "audio_only": "pcm_f32le_wav",
                                   "mix_phase": "post_bus_pre_master", "saves_plan_revisions": False},
            "output_evidence": {"type": "output_review", "plan_flag": "--plan",
                                "batch_command": "review-cuts", "max_range_ms": 10000,
                                "artifacts": ["mapping", "transcript", "frames", "pre_master_mix"],
                                "frames_and_mix_require_allow_media": True,
                                "card_coverage": "source_ranges", "advisory_only": True},
            "local_evidence": {"requires_analysis_id": False, "optional_local_asr": True,
                               "media_requires_allow_media": True},
            "audio_preflight": {"command": "audio-preflight", "audio_only": True, "aac_prediction": True,
                                "native_source_stream_metrics": ["lufs", "true_peak_dbtp", "lra"],
                                "per_stream_gain_1.2": "timeline[].stream_gains",
                                "peak_strategies_1.2": ["preserve", "limit"] if filters.issuperset(PEAK_LIMIT_FILTERS)
                                else ["preserve"]},
            "master_normalization": ["off", "two_pass"] if "loudnorm" in filters else [],
            "composition": {"video_items": ["video", "image", "solid", "text"], "audio_items": ["audio", "tone"],
                            "video_effects": [kind for kind in VIDEO_FX if kind in visual_effects],
                            "audio_effects": [fx for fx in AUDIO_FX if fx not in {"pitch_shift", "denoise"}
                                              or {"pitch_shift": "rubberband", "denoise": "afftdn"}[fx] in filters],
                            "animations": {"video": [*VIDEO_ANIM, *text_animation("1.2"),
                                                                    *[f"masks.<mask_id>.{key}" for key in MASK_PARAMS]],
                                           "effect_parameters": {kind: list(params) for kind, params in EFFECT_ANIM.items()
                                                                 if kind in visual_effects and params},
                                           "audio": list(AUDIO_ANIM),
                                           "1.2_track_and_bus": ["gain_db"], "interpolation": list(INTERPOLATION)},
                            "retime_video": ["rate", "hold", "ramp"], "retime_audio": ["rate"],
                            "masks": ["rect", "ellipse"], "mask_spaces": ["element", "canvas"],
                            "mask_feather_rel": MASK_PARAMS["feather_rel"],
                            "effect_masks": {kind: "canvas" if kind in POST_FX else "element"
                                             for kind in visual_effects if kind in (*GRADE_FX, *POST_FX)},
                            "video_track_transitions": list(TRANSITIONS), "transition_directions": list(DIRECTIONS),
                            "blend_modes": list(BLEND_MODES if filters.issuperset(VISUAL_FILTERS["blend_modes"]) else ("normal",)),
                            "text": ["spans", "highlights", "reveal_fraction", "counter_1.2"], "ducking": True,
                            "delivery_1.2": ["chapters", "subtitles", "stills", "stems"], "tail_1.2": True,
                            "video_items_1.2": ["adjustment", "sequence_video"], "audio_items_1.2": ["sequence_audio"],
                            "color_effects_1.2": [kind for kind in GRADE_FX if kind in visual_effects],
                            "spatial_effects_1.2": [kind for kind in ("corner_pin", "directional_blur")
                                                    if kind in visual_effects],
                            "visual_profile": {
                                "clock": "Global output frame grid; sampled visual curves use rational milliseconds",
                                "blur": "Gaussian sigma = radius_rel × shorter canvas side, color only",
                                "directional_blur": "Nine equally weighted bilinear samples along a centered line; "
                                                    "clamp to canvas edge; clockwise degrees from right; alpha unchanged",
                                "mask_feather": "Linear ramp centered at edge; rect pixel distances, ellipse "
                                                "normalized radial distance scaled by the smaller semi-axis",
                                "blend_space": "8-bit nonlinear SDR RGB; multiply A*B, screen 1-(1-A)*(1-B), "
                                               "add min(1,A+B), overlay 2*A*B for A<=0.5 else 1-2*(1-A)*(1-B). "
                                               "A is the backdrop, B is the layer; normalized channels, source-over alpha",
                                "required_ffmpeg_filters": {kind: list(names) for kind, names in VISUAL_FILTERS.items()},
                            },
                            "sequence_retime_1.2": ["rate=1"]},
        },
        "limitations": {"max_items": MAX_ITEMS, "max_keyframes": MAX_KEYS, "max_tracks_per_type": MAX_TRACKS,
                        "max_duration_ms": MAX_DURATION, "max_pixels": 8294400, "max_excerpt_ms": 60000,
                        "max_reverse_source_ms": 7500, "max_expanded_items": 1800, "max_sequence_depth": 3,
                        "max_local_evidence_interval_ms": 60000, "max_local_evidence_batch_ms": 300000,
                        "max_evidence_frames_per_batch": 120, "max_evidence_items": 20,
                        "max_overview_bins_per_source": 24, "max_overview_frames_per_source": 12,
                        "max_exact_evidence_interval_ms": 10000, "max_exact_evidence_batch_ms": 60000,
                        "min_contact_sheet_step_ms": {"local": 500, "exact": 20},
                        "max_sequences": 16, "audio_dsp_full_element_only": True},
        "hardware": {key: machine[key] for key in ("ffmpeg", "ffprobe", "gpus", "nvenc", "libx264",
                     "asr_installed", "cuda_devices", "cuda_compute_types") if key in machine},
        "fonts": [{"font_id": "default", "label": "System sans with Cyrillic"}],
        "assets": [project.public(entry) for entry in project.media.values() if entry["kind"] != "source"]
        if project else [],
        "edit_plan_schema": {"file": "edit-plan.schema.json", "draft": "2020-12"},
    }


if __name__ == "__main__":
    generate_schemas()
