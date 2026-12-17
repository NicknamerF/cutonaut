import math
import os
import shutil
from pathlib import Path

from . import __version__
from .common import CrabError, digest, notice
from .curves import expression
from .media import ffmpeg, hardware, media_input, probe, seconds
from .project import stream_of
from .timeline import require


def color(value):
    return "0x" + value[1:]


def even(value):
    return max(2, 2 * round(value / 2))


def font_path():
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    return next((path for path in [fonts / "arial.ttf", fonts / "segoeui.ttf",
                                   Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
                 if path.is_file()), None)


def current_effect(item, kind, local):
    return next((fx.get("params", fx) for fx in item.options.get("effects", []) if fx["type"] == kind
                 and fx.get("start_ms", 0) <= local < fx.get("end_ms", item.duration)), None)


def segment_at(item, local):
    offset = 0
    for segment in item.segments:
        if local < offset + segment.duration:
            return segment, local - offset
        offset += segment.duration
    raise CrabError("VIDEO_RETIME", f"Frame lies outside retime for {item.id}", exit_code=3)


def active_layers(tl, clock):
    for track in tl.video:
        active = [item for item in track.items if item.start <= clock < item.end]
        if len(active) == 2 and active[1].cross_in and not active[1].clip:
            yield tuple(active)
        else:
            yield from active


class Graph:
    def __init__(self, tl, work, start, end):
        self.tl = tl
        self.work = work
        self.start = start
        self.end = end
        self.now = tl.frame_time(start)
        self.count = end - start
        self.fps = f"{tl.fps.numerator}/{tl.fps.denominator}"
        self.span = seconds(tl.frame_time(self.count))
        self.w = tl.output["width"]
        self.h = tl.output["height"]
        self.inputs = []
        self.filters = []
        self.texts = 0

    def input(self, args):
        index = len(self.inputs)
        self.inputs.append(args)
        return index

    def chain(self, source, filters):
        label = f"v{len(self.filters)}"
        self.filters.append(f"{source}{filters}[{label}]")
        return f"[{label}]"

    def split(self, label):
        prefix = f"v{len(self.filters)}"
        first, second = f"[{prefix}a]", f"[{prefix}b]"
        self.filters.append(f"{label}split=2{first}{second}")
        return first, second

    def blend(self, original, changed, mix):
        return self.chain(original + changed, f"blend=all_expr='A*(1-({mix}))+B*({mix})':shortest=1")

    def grade(self, label, item, local):
        active = [fx for fx in item.options.get("effects", []) if fx["type"] in {"color", "exposure", "lut3d"}
                  and fx.get("start_ms", 0) <= local < fx.get("end_ms", item.duration)]
        if not active:
            return label
        image, alpha = self.split(self.chain(label, "format=yuva420p"))
        alpha = self.chain(alpha, "alphaextract")
        image = self.chain(image, "format=yuv420p")
        for fx in active:
            p = fx.get("params", fx)
            if fx["type"] == "color":
                image = self.chain(image, f"eq=brightness={p.get('brightness', 0)}:contrast={p.get('contrast', 1)}:"
                                   f"saturation={p.get('saturation', 1)}:gamma={p.get('gamma', 1)}")
            elif fx["type"] == "exposure":
                image = self.chain(image, f"exposure=exposure={p['ev']}:black=0,format=yuv420p")
            else:
                entry = item.luts[p["lut_asset_id"]]
                filename = f"lut-{entry['fingerprint'].split(':')[1]}.cube"
                if not (self.work / filename).exists():
                    shutil.copyfile(entry["path"], self.work / filename)
                mix = p.get("mix", 1)
                if 0 < mix < 1:
                    before, image = self.split(image)
                if mix:
                    image = self.chain(image, f"lut3d=file={filename}:interp=tetrahedral,format=yuv420p")
                if 0 < mix < 1:
                    image = self.blend(before, image, str(mix))
        return self.chain(image + alpha, "alphamerge,format=yuva420p")

    def canvas(self, bg, width=None, height=None):
        return self.chain("", f"color=c={bg}:s={width or self.w}x{height or self.h}:r={self.fps}:"
                          f"d={self.span},format=yuva420p")

    def text(self, item, width, height):
        options = item.options
        payload = options if options.get("legacy_overlay") else options["text"]
        content = payload["text" if options.get("legacy_overlay") else "content"]
        size = max(6, round(self.h * payload.get("size_rel", .045)))
        # A conservative width estimate keeps long, unbroken strings inside the draw area.
        import textwrap
        columns = max(4, int(width / (.9 * size)))
        text = "\n".join(line for original in content.split("\n")
                         for line in (textwrap.wrap(original, columns, replace_whitespace=False) or [""]))
        require(len(text.splitlines()) * (size * 1.25) < height + size // 2, "TEXT_LAYOUT",
                f"Text {item.id} exceeds its box; increase its height or reduce the text size")
        font = font_path()
        if font is None:
            raise CrabError("FONT_UNAVAILABLE", "Install Arial, Segoe UI, or DejaVu Sans", exit_code=3)
        if not (self.work / "font.ttf").exists():
            shutil.copyfile(font, self.work / "font.ttf")
        self.texts += 1
        name = f"caption-{self.texts}.txt"
        (self.work / name).write_text(text, encoding="utf-8")
        label = self.canvas("black@0", width, height)
        fill = color(payload.get("color", "#FFFFFF"))
        stroke = color(payload.get("outline_color", "#000000"))
        border = round(self.h * payload.get("outline_rel", .002))
        return self.chain(label, f"drawtext=fontfile=font.ttf:textfile={name}:expansion=none:"
                          f"fontsize={size}:fontcolor={fill}:borderw={border}:bordercolor={stroke}:"
                          "x=(w-tw)/2:y=(h-th)/2")

    def input_video(self, item, local):
        segment, offset = segment_at(item, local)
        first = segment.at(offset)
        slice_end = min(segment.duration, offset + self.tl.frame_time(self.count))
        last = segment.at(slice_end)
        low, high = min(first, last), max(first, last)
        idx = self.input(media_input(item.entry["path"], low))
        source = f"[{idx}:{item.streams[0]}]"
        if segment.rate == 0:
            return self.chain(source, f"loop=loop={self.count}:size=1:start=0,"
                              f"settb=expr=1/({self.fps}),setpts=N,trim=end_frame={self.count}")
        rate = float(abs(segment.rate + (segment.to_rate - segment.rate) * offset / segment.duration))
        end_rate = float(abs(segment.rate + (segment.to_rate - segment.rate) * slice_end / segment.duration))
        chain = []
        if segment.rate < 0:
            stream = stream_of(item.entry, "video", item.streams[0])
            fps = min(240, max(30, stream["fps_num"] / stream["fps_den"]))
            estimated = float(high-low) / 1000 * fps * stream["display_width"] * stream["display_height"] * 4
            require(estimated <= 192 * 1024**2, "REVERSE_MEMORY",
                    f"Reverse segment {item.id} exceeds 192 MiB decoded frame budget; use shorter pieces")
            chain.extend([f"trim=duration={seconds(high-low)}", "reverse", "setpts=PTS-STARTPTS"])
        if abs(end_rate - rate) > 1e-8:
            a = (end_rate - rate) / float((slice_end - offset) / 1000)
            chain += [f"setpts='2*PTS/(sqrt(max(0,{rate*rate}+2*({a})*PTS*TB))+{rate})'"]
        elif rate != 1:
            chain += [f"setpts=PTS/{rate:.12g}"]
        chain.extend([f"tpad=stop_mode=clone:stop_duration={self.span}",
                      f"fps={self.fps}:start_time=0:round=near", f"trim=end_frame={self.count}"])
        return self.chain(source, ",".join(chain))

    def geometry(self, item, source_w, source_h):
        cfg = item.options
        transform = cfg.get("transform", {})
        if item.clip:
            return self.w, self.h, .5, .5, .5, .5
        if cfg.get("legacy_overlay"):
            x, y = cfg.get("x", .5), cfg.get("y", .88 if item.type == "text" else .5)
            anchor_x, anchor_y = {"center": (.5, .5), "top_left": (0, 0), "bottom_center": (.5, 1)}[
                cfg.get("anchor", "center")]
            if item.type == "text":
                width = even(self.w * cfg.get("max_width_rel", .9))
                size = max(6, round(self.h * cfg.get("size_rel", .045)))
                estimated = max(4, int(width / (.9 * size)))
                rows = sum(max(1, math.ceil(len(row) / estimated)) for row in cfg["text"].split("\n"))
                height = even(max(size * 1.3, rows * size * 1.4))
                return width, height, x, y, anchor_x, anchor_y
            width = even(self.w * cfg["width_rel"])
            return width, even(width * source_h / source_w), x, y, anchor_x, anchor_y
        w, h = transform.get("width_rel"), transform.get("height_rel")
        width, height = (w or 1) * self.w, (h or 1) * self.h
        if item.type in {"video", "image", "sequence_video"} and (w is None) != (h is None):
            if w is None:
                width = height * source_w / source_h
            else:
                height = width * source_h / source_w
        return (even(width * transform.get("scale_x", 1)), even(height * transform.get("scale_y", 1)),
                transform.get("x", .5), transform.get("y", .5),
                transform.get("anchor_x", .5), transform.get("anchor_y", .5))

    def alpha(self, label, opacity, masks):
        if not masks and opacity == "1":
            return label
        if not masks and opacity.replace(".", "", 1).isdigit():
            return self.chain(label, f"format=rgba,colorchannelmixer=aa={opacity},format=yuva420p")
        factors = [f"({opacity})"]
        for mask in masks:
            x, y, w, h = (mask[key] for key in ("x", "y", "w", "h"))
            if mask["type"] == "rect":
                unit = f"between(X/W,{x},{x+w})*between(Y/H,{y},{y+h})"
            else:
                unit = f"lte(pow((X/W-{x+w/2})/{w/2},2)+pow((Y/H-{y+h/2})/{h/2},2),1)"
            factors.append(f"(1-({unit}))" if mask.get("invert") else f"({unit})")
        alpha = "*".join(factors)
        return self.chain(label, "format=yuva420p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':"
                          f"a='alpha(X,Y)*{alpha}'")

    def warp(self, label, params):
        points = [(row["x"], row["y"]) for row in params["corners"]]
        dimensions = ":".join(f"x{i}={x}*W:y{i}={y}*H" for i, (x, y) in
                              enumerate((points[0], points[1], points[3], points[2])))
        image = self.chain(label, f"scale={self.w}:{self.h}:flags=bicubic,setsar=1,format=yuva420p,"
                           f"perspective={dimensions}:sense=destination:interpolation=linear")
        edges = []
        for (ax, ay), (bx, by) in zip(points, [*points[1:], points[0]]):
            edges.append(f"gte(({bx-ax})*(Y/H-{ay})-({by-ay})*(X/W-{ax}),0)")
        polygon = "*".join(edges)
        return self.chain(image, "geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':"
                          f"a='alpha(X,Y)*{polygon}'")

    def prepare(self, item, local):
        crop = item.options.get("crop") or current_effect(item, "crop", local)
        sw, sh = self.w, self.h
        if item.entry:
            stream = stream_of(item.entry, "video", item.streams[0] if item.streams else None)
            sw, sh = stream["display_width"], stream["display_height"]
        if item.sequence:
            sw, sh = item.sequence.output["width"], item.sequence.output["height"]
        if crop:
            sw, sh = sw * crop["w"], sh * crop["h"]
        w, h, x, y, ax, ay = self.geometry(item, sw, sh)
        require(w <= 7680 and h <= 7680 and w*h <= 16777216, "TRANSFORM_LIMIT",
                f"Element {item.id} exceeds scaled pixel budget")
        transform = item.options.get("transform", {})
        clock_t = f"(1000*t+{float(local):.9f})"
        clock_T = f"(1000*T+{float(local):.9f})"
        if item.type == "text":
            label = self.text(item, w, h)
        elif item.type == "solid":
            label = self.canvas(color(item.options["color"]), w, h)
        else:
            if item.type == "sequence_video":
                previous = self.tl, self.w, self.h, self.now
                self.tl = item.sequence
                self.w, self.h = self.tl.output["width"], self.tl.output["height"]
                self.now = item.segments[0].start + local
                try:
                    label = self.composite(list(active_layers(self.tl, self.now)))
                finally:
                    self.tl, self.w, self.h, self.now = previous
            elif item.type == "image":
                idx = self.input(["-loop", "1", "-framerate", self.fps, *media_input(item.entry["path"])])
                label = f"[{idx}:v:0]"
            else:
                label = self.input_video(item, max(0, local))
            # Scale to square-pixel display geometry before applying normalized crop and fit.
            filters = ["scale=iw*sar:ih:flags=bicubic", "setsar=1"]
            if crop:
                filters.append(f"crop=w=max(2\\,iw*{crop['w']}):h=max(2\\,ih*{crop['h']}):"
                               f"x=iw*{crop['x']}:y=ih*{crop['y']}")
            cover = item.options.get("fit") == "cover"
            filters.extend(["format=yuva420p",
                            f"scale={w}:{h}:force_original_aspect_ratio={'increase' if cover else 'decrease'}:"
                            "force_divisible_by=2:flags=bicubic", "setsar=1"])
            if cover:
                filters.append(f"crop={w}:{h}")
            else:
                pad = color(self.tl.output["background"]) if item.clip else "black@0"
                filters.append(f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={pad}")
            label = self.chain(label, ",".join(filters))
        if zoom := current_effect(item, "zoom", local):
            delta = zoom["to_scale"] - zoom["from_scale"]
            step = 1000 / float(self.tl.fps)
            base = float(local) - zoom["start_ms"]
            u = f"clip(({base}+on*{step})/{zoom['end_ms']-zoom['start_ms']},0,1)"
            easing = f"({u})*({u})*(3-2*({u}))" if zoom.get("easing", "ease_in_out") == "ease_in_out" else u
            z = f"{zoom['from_scale']}+({delta})*({easing})"
            label = self.chain(label, f"zoompan=z='{z}':x='clip(iw*{zoom.get('cx', .5)}-iw/(2*zoom),0,iw-iw/zoom)':"
                               f"y='clip(ih*{zoom.get('cy', .5)}-ih/(2*zoom),0,ih-ih/zoom)':"
                               f"d=1:s={w}x{h}:fps={self.fps},format=yuva420p")
        label = self.grade(label, item, local)
        for fx in item.options.get("effects", []):
            if fx["type"] == "blur_region" and fx["start_ms"] <= local < fx["end_ms"]:
                left, top = 2 * int(fx["x"] * w / 2), 2 * int(fx["y"] * h / 2)
                region_w = min(w-left, even(fx["w"] * w))
                region_h = min(h-top, even(fx["h"] * h))
                sigma = max(.1, min(w, h) * .04 * fx["intensity"] / 100)
                original, patch = self.split(self.chain(label, "format=yuv420p"))
                patch = self.chain(patch, f"crop={region_w}:{region_h}:{left}:{top},gblur=sigma={sigma}:steps=2")
                label = self.chain(self.overlay(original, patch, str(left), str(top)), "format=yuva420p")
        if item.options.get("overlays"):
            for overlay in item.options["overlays"]:
                if overlay.start <= local < overlay.end:
                    overlay_label, ox, oy = self.prepare(overlay, local - overlay.start)
                    label = self.overlay(label, overlay_label, ox, oy)
        if transform.get("flip_x"):
            label = self.chain(label, "hflip")
        if transform.get("flip_y"):
            label = self.chain(label, "vflip")
        if fade := current_effect(item, "fade_video", local):
            elapsed = float(local) - fade["start_ms"]
            length = fade["end_ms"] - fade["start_ms"]
            delta = fade["to_opacity"] - fade["from_opacity"]
            mix = f"{fade['from_opacity']}+({delta})*clip((1000*T+{elapsed})/{length},0,1)"
            label = self.alpha(label, mix, [])
            label = self.overlay(self.canvas(color(self.tl.output["background"])), label, "0", "0")
        opacity = expression(item.options, "opacity", item.options.get("opacity", 1), clock_T)
        label = self.alpha(label, opacity, item.options.get("masks", []))
        if warp := current_effect(item, "corner_pin", local):
            return self.warp(label, warp), "0", "0"
        angle = expression(item.options, "transform.rotation_deg", transform.get("rotation_deg", 0), clock_t)
        if angle != "0":
            side = even(math.hypot(w, h) + 2)
            label = self.chain(label, f"rotate=angle='({angle})*PI/180':ow={side}:oh={side}:fillcolor=black@0")
        # In a sequential dissolve the incoming opaque clip replaces the outgoing sample gradually.
        if item.clip and item.cross_in and local < item.cross_in:
            label = self.alpha(label, f"clip(({clock_T})/{float(item.cross_in):.9f},0,1)", [])
        px = expression(item.options, "transform.x", x, clock_t)
        py = expression(item.options, "transform.y", y, clock_t)
        dx, dy = (.5 - ax) * w, (.5 - ay) * h
        fx = f"main_w*({px})-overlay_w/2"
        fy = f"main_h*({py})-overlay_h/2"
        if dx or dy:
            fx += f"+({dx})*cos(({angle})*PI/180)-({dy})*sin(({angle})*PI/180)"
            fy += f"+({dx})*sin(({angle})*PI/180)+({dy})*cos(({angle})*PI/180)"
        return label, fx, fy

    def overlay(self, canvas, image, x, y):
        return self.chain(canvas + image, f"overlay=x='{x}':y='{y}':eval=frame:format=yuv420:shortest=1")

    def transition(self, canvas, outgoing, incoming):
        labels = []
        for item in (outgoing, incoming):
            image, x, y = self.prepare(item, self.now - item.start)
            frame = self.overlay(self.canvas("black@0"), image, x, y)
            labels.append(self.chain(frame, "format=yuva420p,premultiply=inplace=1"))
        interval = float(incoming.cross_in)
        local = float(self.now - incoming.start)
        u = f"clip((1000*T+{local})/{interval},0,1)"
        mix = {"linear": u, "ease_in": f"pow({u},2)", "ease_out": f"(1-pow(1-({u}),2))",
               "ease_in_out": f"(pow({u},2)*(3-2*({u})))", "step": f"gte({u},1)"}[incoming.cross_easing]
        blended = self.blend(*labels, mix)
        frame = self.chain(blended, "unpremultiply=inplace=1,format=yuva420p")
        return self.overlay(canvas, frame, "0", "0")

    def composite(self, layers):
        require(len(layers) <= 16, "LAYERS_LIMIT", "At most 16 simultaneously visible items per sequence")
        bg = "black@0" if self.tl.alpha_mode == "transparent" else color(self.tl.output["background"])
        canvas = self.canvas(bg)
        for item in layers:
            if isinstance(item, tuple):
                canvas = self.transition(canvas, *item)
                continue
            local = self.now - item.start
            if item.type == "adjustment":
                original, changed = self.split(canvas)
                changed = self.grade(changed, item, local)
                opacity = expression(item.options, "opacity", item.options.get("opacity", 1), f"(1000*T+{float(local)})")
                canvas = self.blend(original, changed, opacity)
            else:
                label, x, y = self.prepare(item, local)
                canvas = self.overlay(canvas, label, x, y)
        return canvas

    def build(self, layers):
        canvas = self.composite(layers)
        require(len(self.inputs) <= 32, "LAYERS_LIMIT", "At most 32 simultaneous media inputs in expanded video graph")
        out = self.chain(canvas, "format=yuv420p")
        return [arg for args in self.inputs for arg in args], out


def timeline_boundaries(tl):
    for track in tl.video:
        for item in track.items:
            times = [item.start, item.end, item.start + item.cross_in]
            cursor = item.start
            for segment in item.segments:
                cursor += segment.duration
                times.append(cursor)
            for child in item.options.get("overlays", []):
                times.extend([item.start + child.start, item.start + child.end])
            for effect in item.options.get("effects", []):
                times += [item.start + effect[key] for key in ("start_ms", "end_ms") if key in effect]
            if item.sequence:
                segment = item.segments[0]
                times.extend(item.start + point - segment.start for point in timeline_boundaries(item.sequence)
                             if segment.start <= point <= segment.end)
            yield from times


def boundaries(tl, start, end):
    cuts = {start, end}
    cuts.update(tl.frame(point) for point in timeline_boundaries(tl) if start < tl.frame(point) < end)
    span = max(1, int(30 * tl.fps))
    for left, right in zip(sorted(cuts), sorted(cuts)[1:]):
        yield from ((pos, min(right, pos + span)) for pos in range(left, right, span))


def encoder(codec, quality):
    if codec == "h264_nvenc":
        return ["-c:v", codec, "-preset", "p4", "-tune", "hq", "-rc", "vbr",
                "-cq", str({"review": 28, "standard": 20, "high": 16}[quality]), "-b:v", "0"]
    return ["-c:v", codec, "-preset", "veryfast", "-crf", str({"review": 28, "standard": 20, "high": 16}[quality]),
            "-threads", "4"]


def visual_fingerprints(item):
    if item.entry:
        yield item.entry["fingerprint"]
    for asset in item.luts.values():
        yield asset["fingerprint"]
    for overlay in item.options.get("overlays", []):
        yield from visual_fingerprints(overlay)
    if item.sequence:
        for track in item.sequence.video:
            for child in track.items:
                yield from visual_fingerprints(child)


def render_video(tl, project, work, start, end, requested):
    machine = hardware()
    if requested == "cpu" or (requested == "auto" and not machine["nvenc"]):
        codec = "libx264"
        require(machine["libx264"], "ENCODER_UNAVAILABLE", "FFmpeg needs libx264 for CPU encoding")
        if requested == "auto":
            tl.warn("NVENC_FALLBACK", "NVENC unavailable; CPU encoding selected")
            notice("NVENC unavailable. Using libx264 on CPU.")
    else:
        require(machine["nvenc"], "ENCODER_UNAVAILABLE", "NVENC probe failed; use --encoder cpu")
        codec = "h264_nvenc"
    chunks = list(boundaries(tl, start, end))
    cache_dir = project.root / "cache" / "video"
    cache_dir.mkdir(exist_ok=True)
    hits = 0
    temporary = work / "segment.mp4"
    concat = work / "segments.ffconcat"
    rows = ["ffconcat version 1.0"]
    for number, (lo, hi) in enumerate(chunks, 1):
        layers = list(active_layers(tl, tl.frame_time(lo)))
        flat = [item for layer in layers for item in (layer if isinstance(layer, tuple) else (layer,))]
        require(len(layers) <= 16, "LAYERS_LIMIT", "At most 16 simultaneously visible items")
        graph = Graph(tl, work, lo, hi)
        inputs, tag = graph.build(layers)
        script = work / "scene.ffgraph"
        script.write_text(";\n".join(graph.filters), encoding="utf-8")
        resources = [fingerprint for item in flat for fingerprint in visual_fingerprints(item)]
        contents = [file.read_text(encoding="utf-8") for file in
                    (work / f"caption-{i}.txt" for i in range(1, graph.texts + 1))]
        font = (work / "font.ttf").read_bytes().hex() if contents else ""
        key = digest([__version__, "video-5", machine["ffmpeg"], codec, tl.output, hi-lo, graph.filters,
                      [Path(arg).name if isinstance(arg, Path) else arg for arg in inputs],
                      resources, contents, digest(font)])
        cached = cache_dir / f"{key}.mp4"
        if cached.is_file() and cached.stat().st_size:
            hits += 1
            cached.touch()
        else:
            args = [*inputs, "-filter_complex_script", script, "-map", tag, "-frames:v", str(hi-lo),
                    "-an", *encoder(codec, tl.output["quality"]), "-pix_fmt", "yuv420p",
                    "-video_track_timescale", str(tl.fps.numerator), "-bf", "0",
                    "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", temporary]
            try:
                ffmpeg(args, cwd=work)
            except CrabError as error:
                if codec != "h264_nvenc" or requested != "auto" or not machine["libx264"] or not any(
                    word in str(error).lower() for word in ("nvenc", "cuda", "initializeencoder")
                ):
                    raise
                tl.warn("NVENC_FALLBACK", "NVENC failed during encoding; retried whole video with libx264")
                notice("NVENC failed during rendering. Retrying with libx264 on CPU.")
                return render_video(tl, project, work, start, end, "cpu")
            produced = probe(temporary)["streams"][0].get("nb_frames")
            require(produced is not None and int(produced) == hi - lo, "VIDEO_SEGMENT_QC",
                    f"Frames [{lo},{hi}): produced {produced}, expected {hi-lo}. "
                    f"Active layers: {', '.join(item.id for item in flat)}")
            project.assert_stable()
            temporary.replace(cached)
        rows += [f"file ../../cache/video/{key}.mp4", f"duration {seconds(tl.frame_time(hi-lo))}"]
        notice(f"Video {number}/{len(chunks)}: {hi-start}/{end-start} frames")
    concat.write_text("\n".join(rows) + "\n", encoding="ascii")
    return concat, codec, {"video_hits": hits, "video_built": len(chunks) - hits}
