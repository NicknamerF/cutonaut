"""On-demand reference backed by the installed edit-plan schema."""
from . import __version__
from .common import CutonautError
from .contracts import (AUDIO_FX, BASIC_VIDEO, LEGACY_AUDIO, PEAK_LIMIT_FILTERS, TRANSITIONS,
                        VIDEO_12, VERSIONS, VISUAL_FILTERS, schema_for)

LAYERS = "composition/video_tracks/[]"
SOUND = "composition/audio_tracks/[]"
CLIP = "timeline/[]"

RATE = {"mode": "rate", "rate": 1, "duration_ms": 1000}
RETIME = {"source_start_ms": 0, "segments": [RATE]}
GAIN_CURVE = [{"property": "gain_db", "keyframes": [{"offset_ms": 0, "value": -12}, {"offset_ms": 500, "value": -6}]}]
MEDIA = {"item_id": "clip", "start_ms": 0, "duration_ms": 1000}
EXAMPLE_PARAMS = {
    "crop": {"x": .1, "y": .1, "w": .8, "h": .8},
    "color": {"saturation": .8},
    "zoom": {"from_scale": 1, "to_scale": 1.15},
    "fade_video": {"from_opacity": 0, "to_opacity": 1},
    "blur_region": {"x": .1, "y": .1, "w": .3, "h": .3, "intensity": 6},
    "caption": {"text": "Chapter one"},
    "image_overlay": {"asset_id": "image", "width_rel": .3},
    "blur": {"radius_rel": .03},
    "exposure": {"ev": .35},
    "lut3d": {"lut_asset_id": "look", "mix": .5},
    "corner_pin": {"corners": [{"x": .1, "y": .1}, {"x": .9, "y": .15}, {"x": .9, "y": .9}, {"x": .1, "y": .85}]},
    "directional_blur": {"angle_deg": 45, "length_rel": .06},
    "gain": {"db": -3},
    "mute": {},
    "gain_ramp": {"from_db": -12, "to_db": 0},
    "fade_audio": {"direction": "out"},
    "highpass": {"frequency_hz": 80},
    "lowpass": {"frequency_hz": 8000},
    "eq_band": {"frequency_hz": 1000, "gain_db": -2, "q": 1},
    "compressor": {"threshold_dbfs": -18, "ratio": 2, "attack_ms": 10, "release_ms": 100},
    "denoise": {"strength": .4, "mode": "light"},
    "delay": {"delay_ms": 180, "feedback": .2, "mix": .15},
    "reverb": {"room": .35, "mix": .15, "damping": .5},
    "pitch_shift": {"semitones": 2, "preserve_duration": True},
}
EFFECT_NOTES = {
    "crop": "Select a normalized rectangle contained in the source picture.",
    "color": "Adjust SDR color; layered color also accepts gamma.",
    "zoom": "Interpolate a zoom over the selected interval.",
    "fade_video": "Interpolate clip opacity over the selected interval.",
    "blur_region": "Soften a bounded rectangular region.",
    "caption": "Burn a short label into the image.",
    "image_overlay": "Burn a registered image over the picture.",
    "blur": "Soften the layer or a masked canvas region.",
    "exposure": "Shift brightness in exposure stops.",
    "lut3d": "Apply the look of a registered Cube asset.",
    "corner_pin": "Map the four clockwise corners onto a convex quad.",
    "directional_blur": "Soften the layer along a line at the specified angle.",
    "gain": "Adjust amplitude by decibels.",
    "mute": "Silence the selected interval.",
    "gain_ramp": "Move between two gain levels.",
    "fade_audio": "Fade in or out with an optional curve.",
    "highpass": "Reduce frequencies below a cutoff.",
    "lowpass": "Reduce frequencies above a cutoff.",
    "eq_band": "Boost or cut around one frequency.",
    "compressor": "Reduce level variation above a threshold.",
    "denoise": "Apply light frequency-domain noise reduction.",
    "delay": "Mix in decaying repeats.",
    "reverb": "Add a synthetic room response.",
    "pitch_shift": "Shift pitch while keeping duration.",
}


def effect_rows(prefix, path, registry, *, layered=False, timed=False):
    for name in registry:
        params = EXAMPLE_PARAMS[name]
        if layered:
            example = {"effect_id": "fx", "type": name, "params": params}
        else:
            example = {"command_id": "fx", "type": name, "start_ms": 0, "end_ms": 1000, **params}
        needs = {"denoise": ("afftdn",), "pitch_shift": ("rubberband",)}.get(name, VISUAL_FILTERS.get(name, ()))
        if timed and name in AUDIO_FX and name not in ("gain", "gain_ramp", "mute", "fade_audio"):
            note = EFFECT_NOTES[name] + " Apply DSP across the full element."
        else:
            note = EFFECT_NOTES[name]
        yield f"{prefix}.{name}", (f"{path}/[]/@{name}", note, example, needs)


def transition_rows():
    for name in TRANSITIONS:
        yield f"transition.{name}", (
            f"{LAYERS}/transitions/[]/@{name}", "Overlap two adjacent items by exactly duration_ms.",
            {"type": name, "from_item_id": "a", "to_item_id": "b", "duration_ms": 250,
             **({"direction": "right_to_left"} if name != "crossfade" else {})}, (),
        )


GROUPS = {
    "timeline": {
        "clip.stream-gains": (f"{CLIP}/stream_gains", "Set an independent gain for each selected stream.",
                              [{"stream_index": 1, "gain_db": -6}], ()),
        "clip.crossfade": (f"{CLIP}/transition_in/@crossfade", "Overlap the previous clip and reduce output duration.",
                           {"type": "crossfade", "duration_ms": 250}, ()),
        "clip.audio-bed": ("audio_bed/[]", "Place a registered audio asset on OUTPUT time.",
                           {"clip_id": "bed", "asset_id": "music", "in_ms": 0, "out_ms": 1000,
                            "start_ms": 0, "gain_db": -18}, ()),
        **dict(effect_rows("clip.video", f"{CLIP}/video_effects", BASIC_VIDEO)),
        **dict(effect_rows("clip.audio", f"{CLIP}/audio_effects", LEGACY_AUDIO, timed=True)),
    },
    "picture": {
        **dict(effect_rows("visual", f"{LAYERS}/items/[]/@video/effects", VIDEO_12, layered=True)),
        **dict(transition_rows()),
        "layer.adjustment": (f"{LAYERS}/items/[]/@adjustment", "Grade the lower composite on an opaque canvas.",
                             {**MEDIA, "type": "adjustment", "effects": [
                                 {"type": "color", "effect_id": "grade", "params": {"saturation": .8}}]}, ()),
        "layer.mask": (f"{LAYERS}/items/[]/@image/masks/[]", "Cut a shaped window in the layer.",
                       {"mask_id": "window", "type": "ellipse", "space": "element", "x": .1, "y": .1, "w": .8, "h": .8}, ()),
        "layer.blend": (f"{LAYERS}/items/[]/@image/blend_mode", "Choose how an upper layer blends with the backdrop.",
                        "multiply", VISUAL_FILTERS["blend_modes"]),
    },
    "text": {
        **dict(effect_rows("overlay", "overlays", ("caption", "image_overlay"))),
        "text.content": (f"{LAYERS}/items/[]/@text/text/@content", "Style a text layer, optionally with spans and highlights.",
                         {"content": "Chapter one", "size_rel": .07}, ()),
        "text.counter": (f"{LAYERS}/items/[]/@text/text/@counter/counter", "Format a numeric counter for a text layer.",
                         {"value": 42, "prefix": "Score: "}, ()),
    },
    "time": {
        "retime.audio-rate": (f"{SOUND}/items/[]/@audio/retime/segments/[]/@rate", "Use a constant forward audio rate.",
                              {**RATE, "rate": 1.25}, ()),
        "retime.video-rate": (f"{LAYERS}/items/[]/@video/retime/segments/[]/@rate",
                              "Move through video at a constant rate; negative rates reverse short intervals.", {**RATE, "rate": -.5}, ()),
        "retime.hold": (f"{LAYERS}/items/[]/@video/retime/segments/[]/@hold", "Hold the current source frame.",
                        {"mode": "hold", "duration_ms": 1000}, ()),
        "retime.ramp": (f"{LAYERS}/items/[]/@video/retime/segments/[]/@ramp", "Change the video rate smoothly.",
                        {"mode": "ramp", "duration_ms": 1000, "from_rate": .8, "to_rate": 1.5}, ()),
    },
    "animation": {
        "animate.scale-x": (f"{LAYERS}/items/[]/@video/animations/[]/@transform.scale_x",
                            "Change horizontal scale in ELEMENT time. Pair with scale_y for a proportional zoom.",
                            {"property": "transform.scale_x", "keyframes": [
                                {"offset_ms": 0, "value": 1}, {"offset_ms": 500, "value": 1.2}]}, ()),
        "animate.opacity": (f"{LAYERS}/items/[]/@video/animations/[]/@opacity", "Animate layer visibility in ELEMENT time.",
                            {"property": "opacity", "keyframes": [{"offset_ms": 0, "value": 0},
                                                                  {"offset_ms": 500, "value": 1}]}, ()),
        "animate.reveal": (f"{LAYERS}/items/[]/@text/animations/[]/@text.reveal_fraction", "Reveal text over time.",
                           {"property": "text.reveal_fraction", "keyframes": [{"offset_ms": 0, "value": 0},
                                                                              {"offset_ms": 500, "value": 1}]}, ()),
        "animate.counter": (f"{LAYERS}/items/[]/@text/animations/[]/@text.counter.value", "Animate the counter value.",
                            {"property": "text.counter.value", "keyframes": [{"offset_ms": 0, "value": 0},
                                                                             {"offset_ms": 500, "value": 42}]}, ()),
    },
    "sound": {
        **dict(effect_rows("audio", f"{SOUND}/items/[]/@audio/effects", AUDIO_FX, layered=True)),
        "audio.item": (f"{SOUND}/items/[]/@audio", "Place speech, music or effects independently of the picture.",
                       {**MEDIA, "type": "audio", "asset_id": "voice", "stream_index": 0, "retime": RETIME}, ()),
        "audio.tail": (f"{SOUND}/items/[]/@audio/tail_ms", "Keep a bounded post-DSP audio tail. Add it to duration_ms after the retime segments.", 300, ()),
        "audio.track-gain": (f"{SOUND}/animations", "Automate track gain on the composition clock.", GAIN_CURVE, ()),
        "audio.bus-gain": ("composition/audio_buses/[]/animations", "Automate bus gain on the composition clock.", GAIN_CURVE, ()),
        "audio.ducking": ("composition/audio_buses/[]/ducking", "Attenuate a bus while another bus exceeds a threshold.",
                          {"trigger_bus_id": "dialogue", "threshold_dbfs": -28, "attenuation_db": -9,
                           "attack_ms": 50, "release_ms": 350}, ()),
        "audio.peak-limit": ("master_audio/peak_strategy", "Use true-peak limiting with normalization two_pass and limiter enabled.", "limit", PEAK_LIMIT_FILTERS),
    },
    "sequence": {
        "sequence.canvas": ("sequences/[]/canvas", "Choose a canvas for a reusable scene on the root frame and sample grids.",
                                {"width": 640, "height": 360, "alpha_mode": "transparent"}, ()),
        "sequence.video": (f"{LAYERS}/items/[]/@sequence_video", "Use the picture of a defined local scene at rate 1.",
                           {**MEDIA, "type": "sequence_video", "sequence_id": "section", "retime": RETIME}, ()),
        "sequence.audio": (f"{SOUND}/items/[]/@sequence_audio", "Use the sound of a defined local scene at rate 1.",
                           {**MEDIA, "type": "sequence_audio", "sequence_id": "section", "retime": RETIME}, ()),
    },
    "delivery": {
        "delivery.chapters": ("delivery/chapters/[]", "Mark an OUTPUT chapter for MP4.", {"start_ms": 0, "title": "Introduction"}, ()),
        "delivery.subtitles": ("delivery/subtitles/[]", "Export selected root text items as SRT or VTT.",
                               {"artifact_id": "captions", "format": "srt", "item_ids": ["caption"]}, ()),
        "delivery.stills": ("delivery/stills/[]", "Export a frame at an OUTPUT timestamp.",
                            {"artifact_id": "poster", "timestamp_ms": 500, "format": "png"}, ()),
        "delivery.stems": ("delivery/stems/[]", "Export selected named buses before mastering.",
                           {"artifact_id": "voice", "bus_ids": ["dialogue"], "format": "wav"}, ()),
    },
}


def schema_at(schema, version, path):
    branch = schema["oneOf"][VERSIONS.index(version)]
    definitions = schema["$defs"]
    for part in path.split("/"):
        if "$ref" in branch:
            branch = definitions[branch["$ref"].rsplit("/", 1)[-1]]
        if part == "[]":
            branch = branch["items"]
        elif part.startswith("@"):
            tag = part[1:]
            branch = next((option for option in branch["oneOf"] if
                           tag in option.get("required", ()) or any(
                               rule.get("const") == tag for rule in option.get("properties", {}).values())), None)
            if branch is None:
                raise KeyError(tag)
        else:
            branch = branch["properties"][part]
    return branch


def catalog(version, topic=None, operation=None, *, include_schema=False, include_example=False, filters=None):
    if topic is None:
        return {"engine_version": __version__, "protocol_version": version, "supported_protocol_versions": list(VERSIONS),
                "topics": list(GROUPS)}
    schema = schema_for("edit_plan")
    if operation is None:
        return {"protocol_version": version, "topic": topic,
                "operations": [name for name, row in GROUPS[topic].items() if supports(schema, version, row[0])]}
    if operation not in GROUPS[topic]:
        raise CutonautError("CATALOG_OPERATION", f"Unknown operation in {topic}: {operation}")
    path, description, example, needs = GROUPS[topic][operation]
    versions = [candidate for candidate in VERSIONS if supports(schema, candidate, path)]
    if version not in versions:
        raise CutonautError("CATALOG_VERSION", f"{operation} is listed for CEP {', '.join(versions)}")
    result = {"operation": operation, "protocol_version": version, "protocol_versions": versions,
              "description": description, "location": path, "required_ffmpeg_filters": list(needs)}
    if filters is not None:
        result["missing_ffmpeg_filters"] = sorted(set(needs) - set(filters))
    if include_schema:
        fragment = schema_at(schema, version, path)
        # Reuse only the local definitions directly referenced by this fragment.
        def references(node):
            if isinstance(node, dict):
                if "$ref" in node:
                    yield node["$ref"].rsplit("/", 1)[-1]
                for child in node.values():
                    yield from references(child)
            elif isinstance(node, list):
                for child in node:
                    yield from references(child)

        definitions = {name: schema["$defs"][name] for name in sorted(set(references(fragment)))}
        result["schema"] = {**fragment, **({"$defs": definitions} if definitions else {})}
    if include_example:
        result["example"] = example
        result["plan_examples"] = ["edit-plan"] if topic == "timeline" else ["sound-bridge", "keyframes", "sequence-mix"]
    return result


def supports(schema, version, path):
    try:
        schema_at(schema, version, path)
    except KeyError:
        return False
    return True
