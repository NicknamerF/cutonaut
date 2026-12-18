import hashlib
import math
import os
import shutil
from dataclasses import replace
from io import BytesIO
from pathlib import Path

from . import __version__
from .common import CutonautError, digest, notice
from .contracts import POST_FX
from .curves import expression, keyframes, value_at
from .typography import counter_text, rasterize
from .media import ffmpeg, hardware, media_input, probe, seconds
from .performance import backend, measured
from .project import stream_of
from .timeline import require


def color(value):
    return "0x" + value[1:]


def even(value):
    return max(2, 2 * round(value / 2))


def review_profile(tl):
    scale = min(1., 640 / max(tl.output["width"], tl.output["height"]))
    return replace(tl, output={**tl.output, "width": even(tl.output["width"] * scale),
                               "height": even(tl.output["height"] * scale), "quality": "review"},
                   warnings=list(tl.warnings))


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
    raise CutonautError("VIDEO_RETIME", f"Frame lies outside retime for {item.id}", exit_code=3)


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
        self.batch_count = self.count
        self.frame_index = None
        self.decoded = {}
        self.stream_splits = {}

    def input(self, args):
        index = len(self.inputs)
        self.inputs.append(args)
        return index

    def chain(self, source, filters):
        label = f"v{len(self.filters)}"
        self.filters.append(f"{source}{filters}[{label}]")
        return f"[{label}]"

    def source_frame(self, item, local, decode):
        if self.frame_index is None:
            return decode(local)
        index = self.frame_index
        base = local - self.tl.frame_time(index)
        key = (id(item), base)
        if key not in self.decoded:
            previous_count, previous_span = self.count, self.span
            self.count, self.span = self.batch_count, seconds(self.tl.frame_time(self.batch_count))
            try:
                source = decode(base)
            finally:
                self.count, self.span = previous_count, previous_span
            marker = len(self.filters)
            self.filters.append("")
            self.decoded[key] = (source, marker)
            self.stream_splits[marker] = []
        source, marker = self.decoded[key]
        branch = f"[src{marker}_{index}_{len(self.stream_splits[marker])}]"
        self.stream_splits[marker].append(branch)
        return self.chain(branch, f"trim=start_frame={index}:end_frame={index+1},setpts=PTS-STARTPTS")

    def split(self, label):
        prefix = f"v{len(self.filters)}"
        first, second = f"[{prefix}a]", f"[{prefix}b]"
        self.filters.append(f"{label}split=2{first}{second}")
        return first, second

    def blend(self, original, changed, mix):
        return self.chain(original + changed, f"blend=all_expr='A*(1-({mix}))+B*({mix})':shortest=1")

    def sampled(self, item, prefix, params, local):
        result = dict(params)
        for curve in item.options.get("animations", []):
            name = curve["property"]
            if name.startswith(prefix + "."):
                field = name[len(prefix)+1:]
                result[field] = float(value_at(curve["keyframes"], None, local))
        return result

    def visual_expression(self, item, name, default, local, clock):
        if self.frame_index is not None:
            return str(float(value_at(keyframes(item.options, name), default, local)))
        return expression(item.options, name, default, clock)

    def effect_params(self, item, effect, local):
        if "effect_id" in effect:
            return self.sampled(item, f"effects.{effect['effect_id']}", effect["params"], local)
        return effect

    def mask_params(self, item, mask, local):
        return self.sampled(item, f"masks.{mask['mask_id']}", mask, local)

    def grade(self, label, item, local, width, height):
        active = [fx for fx in item.options.get("effects", []) if fx["type"] in {"color", "exposure", "lut3d"}
                  and fx.get("start_ms", 0) <= local < fx.get("end_ms", item.duration)]
        if not active:
            return label
        image, alpha = self.split(self.chain(label, "format=yuva420p"))
        alpha = self.chain(alpha, "alphaextract")
        image = self.chain(image, "format=yuv420p")
        for fx in active:
            p = self.effect_params(item, fx, local)
            mask = self.mask_params(item, fx["mask"], local) if "mask" in fx else None
            if mask:
                before_mask, image = self.split(image)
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
            if mask:
                image = self.blend(before_mask, image, self.mask_factor(self.sized_mask(mask, width, height)))
        return self.chain(image + alpha, "alphamerge,format=yuva420p")

    def canvas(self, bg, width=None, height=None):
        return self.chain("", f"color=c={bg}:s={width or self.w}x{height or self.h}:r={self.fps}:"
                          f"d={self.span},format=yuva420p")

    def styled_text(self, item, width, height, local):
        payload = self.sampled(item, "text", item.options["text"], local)
        if "counter" in payload:
            counter = payload["counter"]
            value = value_at(keyframes(item.options, "text.counter.value"), counter["value"], local)
            content = counter_text(counter, value)
        else:
            content = payload["content"]
        font = font_path()
        if font is None:
            raise CutonautError("FONT_UNAVAILABLE", "Install Arial, Segoe UI, or DejaVu Sans", exit_code=3)
        bold_name = {"arial.ttf": "arialbd.ttf", "segoeui.ttf": "segoeuib.ttf",
                     "DejaVuSans.ttf": "DejaVuSans-Bold.ttf"}[font.name]
        bold = font.with_name(bold_name)
        require(bold.is_file() or not any(row.get("bold") for row in payload.get("spans", [])),
                "FONT_UNAVAILABLE", f"Install the bold companion font {bold_name}")
        image = rasterize(payload, content, width, height, self.h, local, font, bold, item.id)
        png = BytesIO()
        image.save(png, format="PNG")
        data = png.getvalue()
        name = f"styled-{hashlib.sha256(data).hexdigest()}.png"
        path = self.work / name
        if not path.exists():
            path.write_bytes(data)
        return self.chain("", f"movie={name},format=yuva420p,loop=loop={self.count-1}:size=1:start=0,"
                          f"settb=expr=1/({self.fps}),setpts=N,trim=end_frame={self.count}")

    def text(self, item, width, height, local):
        if not item.options.get("legacy_overlay"):
            text = item.options["text"]
            if (any(k in text for k in ("counter", "spans", "highlights", "reveal_fraction"))
                    or text.get("align", "center") != "center"
                    or any(row["property"].startswith("text.") for row in item.options.get("animations", []))):
                return self.styled_text(item, width, height, local)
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
            raise CutonautError("FONT_UNAVAILABLE", "Install Arial, Segoe UI, or DejaVu Sans", exit_code=3)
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

    def geometry(self, item, source_w, source_h, transform):
        cfg = item.options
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
        return (width, height, transform.get("x", .5), transform.get("y", .5),
                transform.get("anchor_x", .5), transform.get("anchor_y", .5))

    def alpha(self, label, opacity, masks):
        if not masks and opacity in ("1", "1.0"):
            return label
        if not masks and opacity.replace(".", "", 1).isdigit():
            return self.chain(label, f"format=rgba,colorchannelmixer=aa={opacity},format=yuva420p")
        factors = [f"({opacity})"]
        factors.extend(f"({self.mask_factor(mask)})" for mask in masks)
        alpha = "*".join(factors)
        return self.chain(label, "format=yuva420p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':"
                          f"a='alpha(X,Y)*{alpha}'")

    def mask_factor(self, mask):
        x, y, w, h = (mask[key] for key in ("x", "y", "w", "h"))
        feather = mask.get("feather_rel", 0)
        if mask["type"] == "rect":
            if feather:
                horizontal = f"min(X/W-{x},{x+w}-X/W)*{mask['_aspect_x']}"
                vertical = f"min(Y/H-{y},{y+h}-Y/H)*{mask['_aspect_y']}"
                unit = f"clip(min({horizontal},{vertical})/{feather}+0.5,0,1)"
            else:
                unit = f"between(X/W,{x},{x+w})*between(Y/H,{y},{y+h})"
        else:
            radius = f"hypot((X/W-{x+w/2})/{w/2},(Y/H-{y+h/2})/{h/2})"
            if feather:
                axis = min(w*mask["_aspect_x"], h*mask["_aspect_y"])/2
                unit = f"clip((1-{radius})*{axis/feather}+0.5,0,1)"
            else:
                unit = f"lte({radius},1)"
        return f"(1-({unit}))" if mask.get("invert") else unit

    def sized_mask(self, mask, width, height):
        return {**mask, "_aspect_x": width/min(width, height), "_aspect_y": height/min(width, height)}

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
        options = item.options
        crop = options.get("crop") or current_effect(item, "crop", local)
        animated_crop = any(row["property"].startswith("crop.") for row in options.get("animations", []))
        if animated_crop:
            crop = self.sampled(item, "crop", crop or {"x": 0, "y": 0, "w": 1, "h": 1}, local)
        sw, sh = self.w, self.h
        if item.entry:
            stream = stream_of(item.entry, "video", item.streams[0] if item.streams else None)
            sw, sh = stream["display_width"], stream["display_height"]
        if item.sequence:
            sw, sh = item.sequence.output["width"], item.sequence.output["height"]
        if crop:
            sw, sh = sw * crop["w"], sh * crop["h"]
        transform = self.sampled(item, "transform", options.get("transform", {}), local)
        w, h, x, y, ax, ay = self.geometry(item, sw, sh, transform)
        scaled_w = even(w * transform.get("scale_x", 1))
        scaled_h = even(h * transform.get("scale_y", 1))
        if any(keyframes(options, f"transform.{key}") for key in ("scale_x", "scale_y")):
            w, h = even(w), even(h)
        else:
            # Previously accepted static scales size the fit box.
            w, h = scaled_w, scaled_h
        require(all(a <= 7680 and b <= 7680 and a*b <= 16777216 for a, b in ((w, h), (scaled_w, scaled_h)))
                and all(transform.get(f"{axis}_rel", 1) * transform.get(scale, 1) <= 4
                        for axis, scale in (("width", "scale_x"), ("height", "scale_y"))), "TRANSFORM_LIMIT",
                f"Element {item.id} exceeds scaled pixel budget")
        clock_t = f"(1000*t+{float(local):.9f})"
        clock_T = f"(1000*T+{float(local):.9f})"
        if item.type == "text":
            label = self.text(item, w, h, local)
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
                def decode_image(_):
                    idx = self.input(["-loop", "1", "-framerate", self.fps, *media_input(item.entry["path"])])
                    return f"[{idx}:v:0]"
                label = self.source_frame(item, local, decode_image)
            else:
                label = self.source_frame(item, local, lambda offset: self.input_video(item, max(0, offset)))
            # Scale to square-pixel display geometry before applying normalized crop and fit.
            filters = ["scale=iw*sar:ih:flags=bicubic", "setsar=1"]
            if crop:
                minimum = 1 if animated_crop else 2
                filters.append(f"crop=w=max({minimum}\\,iw*{crop['w']}):h=max({minimum}\\,ih*{crop['h']}):"
                               f"x=iw*{crop['x']}:y=ih*{crop['y']}:exact={int(animated_crop)}")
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
        label = self.grade(label, item, local, w, h)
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
        masks = [self.mask_params(item, mask, local) for mask in options.get("masks", [])]
        element_masks = [self.sized_mask(mask, w, h) for mask in masks if mask["space"] == "element"]
        original_masks = element_masks and not any(
            keyframes(options, f"masks.{mask['mask_id']}.{field}") or mask.get("feather_rel")
            for mask in element_masks for field in ("x", "y", "w", "h", "feather_rel"))
        if element_masks and not original_masks:
            label = self.alpha(label, "1", element_masks)
        if (w, h) != (scaled_w, scaled_h):
            w, h = scaled_w, scaled_h
            label = self.chain(label, f"scale={w}:{h}:flags=bicubic,setsar=1")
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
        opacity = self.visual_expression(item, "opacity", options.get("opacity", 1), local, clock_T)
        label = self.alpha(label, opacity, element_masks if original_masks else [])
        if warp := current_effect(item, "corner_pin", local):
            return self.canvas_filters(self.warp(label, warp), item, local), "0", "0"
        angle = self.visual_expression(item, "transform.rotation_deg", transform.get("rotation_deg", 0), local, clock_t)
        if angle not in ("0", "0.0"):
            side = even(math.hypot(w, h) + 2)
            label = self.chain(label, f"rotate=angle='({angle})*PI/180':ow={side}:oh={side}:fillcolor=black@0")
        # In a sequential dissolve the incoming opaque clip replaces the outgoing sample gradually.
        if item.clip and item.cross_in and local < item.cross_in:
            label = self.alpha(label, f"clip(({clock_T})/{float(item.cross_in):.9f},0,1)", [])
        px = self.visual_expression(item, "transform.x", x, local, clock_t)
        py = self.visual_expression(item, "transform.y", y, local, clock_t)
        dx, dy = (.5 - ax) * w, (.5 - ay) * h
        fx = f"main_w*({px})-overlay_w/2"
        fy = f"main_h*({py})-overlay_h/2"
        if dx or dy:
            fx += f"+({dx})*cos(({angle})*PI/180)-({dy})*sin(({angle})*PI/180)"
            fy += f"+({dx})*sin(({angle})*PI/180)+({dy})*cos(({angle})*PI/180)"
        if (any(mask["space"] == "canvas" for mask in masks)
                or any(effect["type"] in POST_FX for effect in options.get("effects", []))):
            frame = self.overlay(self.canvas("black@0"), label, fx, fy)
            return self.canvas_filters(frame, item, local), "0", "0"
        return label, fx, fy

    def canvas_filters(self, frame, item, local):
        for effect in item.options.get("effects", []):
            if (effect["type"] not in POST_FX
                    or not effect.get("start_ms", 0) <= local < effect.get("end_ms", item.duration)):
                continue
            params = self.effect_params(item, effect, local)
            size = min(self.w, self.h)
            if effect["type"] == "blur":
                sigma = params["radius_rel"] * size
                if not sigma:
                    continue
                filters = f"gblur=sigma={sigma}:steps=2:planes=7"
            else:
                length = params["length_rel"]
                if not length:
                    continue
                angle = math.radians(params["angle_deg"])
                dx, dy = length*size*math.cos(angle), length*size*math.sin(angle)
                channels = []
                for key, name in (("lum", "lum"), ("cb", "cb"), ("cr", "cr")):
                    denom_w, denom_h = (self.w, self.h) if key == "lum" else (self.w/2, self.h/2)
                    taps = [f"{name}(X+({k*dx/(8*denom_w):.12g})*W,Y+({k*dy/(8*denom_h):.12g})*H)"
                            for k in range(-4, 5)]
                    channels.append(f"{key}='({'+'.join(taps)})/9'")
                filters = "geq=" + ":".join([*channels, "a='alpha(X,Y)'"])
            if "mask" in effect:
                original, frame = self.split(frame)
            frame = self.chain(frame, filters)
            if "mask" in effect:
                mask = self.mask_params(item, effect["mask"], local)
                frame = self.blend(original, frame, self.mask_factor(self.sized_mask(mask, self.w, self.h)))
        masks = [self.sized_mask(self.mask_params(item, mask, local), self.w, self.h)
                 for mask in item.options.get("masks", []) if mask["space"] == "canvas"]
        return self.alpha(frame, "1", masks)

    def overlay(self, canvas, image, x, y):
        return self.chain(canvas + image, f"overlay=x='{x}':y='{y}':eval=frame:format=yuv420:shortest=1")

    def layer_blend(self, canvas, image, mode):
        # Blend straight SDR RGB. Use destination alpha to interpolate between source RGB
        # and the blend function before ordinary source-over.
        backdrop, original = self.split(self.chain(canvas, "format=gbrap"))
        backdrop, backdrop_alpha = self.split(backdrop)
        overlay, overlay_alpha = self.split(self.chain(image, "format=gbrap"))
        overlay = self.chain(overlay, "format=gbrp")
        backdrop = self.chain(backdrop, "format=gbrp")
        overlay, overlay_copy = self.split(overlay)
        formulas = {"multiply": "A*B/255", "screen": "255-(255-A)*(255-B)/255",
                    "add": "min(A+B,255)", "overlay": "if(lte(A,127.5),2*A*B/255,255-2*(255-A)*(255-B)/255)"}
        blended = self.chain(backdrop + overlay, f"blend=all_expr='{formulas[mode]}':shortest=1")
        coverage = self.chain(backdrop_alpha, "alphaextract,scale=in_range=full:out_range=full,format=gbrp")
        fill = self.chain(overlay_copy + blended + coverage, "maskedmerge")
        alpha = self.chain(overlay_alpha, "alphaextract")
        source = self.chain(fill + alpha, "alphamerge,format=yuva420p")
        return self.overlay(original, source, "0", "0")

    def transition(self, canvas, outgoing, incoming):
        frames = []
        for item in (outgoing, incoming):
            image, x, y = self.prepare(item, self.now - item.start)
            frames.append(self.overlay(self.canvas("black@0"), image, x, y))
        interval = float(incoming.cross_in)
        local = float(self.now - incoming.start)
        u = f"clip((1000*T+{local})/{interval},0,1)"
        mix = {"linear": u, "ease_in": f"pow({u},2)", "ease_out": f"(1-pow(1-({u}),2))",
               "ease_in_out": f"(pow({u},2)*(3-2*({u})))", "step": f"gte({u},1)"}[incoming.cross_easing]
        kind = incoming.cross_type
        direction = incoming.cross_direction
        if kind == "crossfade":
            labels = [self.chain(frame, "format=yuva420p,premultiply=inplace=1") for frame in frames]
            blended = self.blend(*labels, mix)
            frame = self.chain(blended, "unpremultiply=inplace=1,format=yuva420p")
        elif kind == "wipe":
            axis = {"left_to_right": "X/W", "right_to_left": "(W-1-X)/W",
                    "top_to_bottom": "Y/H", "bottom_to_top": "(H-1-Y)/H"}[direction]
            frame = self.blend(*frames, f"lt({axis},{mix})")
        else:
            horizontal = direction in {"left_to_right", "right_to_left"}
            sign = 1 if direction in {"left_to_right", "top_to_bottom"} else -1
            extent = (self.w if horizontal else self.h) * sign
            # Use one even-pixel displacement for both frames so 4:2:0
            # overlay rounding cannot introduce a seam at their shared edge.
            shift = f"2*floor(({abs(extent)}/2)*({mix.replace('T', 't')}))"
            distance = f"({sign})*({shift})"
            def moved(base, overlay, offset):
                return self.overlay(base, overlay, offset if horizontal else "0", "0" if horizontal else offset)
            frame = (moved(self.canvas("black@0"), frames[0], distance) if kind == "push" else frames[0])
            frame = moved(frame, frames[1], f"{distance}-({extent})")
        mode = incoming.options.get("blend_mode", "normal")
        return (self.overlay(canvas, frame, "0", "0") if mode == "normal" else self.layer_blend(canvas, frame, mode))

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
                changed = self.grade(changed, item, local, self.w, self.h)
                opacity = expression(item.options, "opacity", item.options.get("opacity", 1), f"(1000*T+{float(local)})")
                canvas = self.blend(original, changed, opacity)
            else:
                label, x, y = self.prepare(item, local)
                mode = item.options.get("blend_mode", "normal")
                if mode == "normal":
                    canvas = self.overlay(canvas, label, x, y)
                else:
                    frame = self.overlay(self.canvas("black@0"), label, x, y)
                    canvas = self.layer_blend(canvas, frame, mode)
        return canvas

    def build(self, layers):
        if self.count > 1 and sampled_layers(layers, self.now):
            frames = []
            initial = self.now
            self.count = 1
            self.span = seconds(self.tl.frame_time(1))
            for index in range(self.batch_count):
                self.frame_index = index
                self.now = initial + self.tl.frame_time(index)
                label = self.composite(layers)
                frames.append(self.chain(label, "trim=end_frame=1,setpts=PTS-STARTPTS"))
            for source, marker in self.decoded.values():
                branches = self.stream_splits[marker]
                op = f"split={len(branches)}" if len(branches) > 1 else "null"
                self.filters[marker] = source + op + "".join(branches)
            canvas = self.chain("".join(frames), f"concat=n={len(frames)}:v=1:a=0,settb=expr=1/({self.fps}),setpts=N")
        else:
            canvas = self.composite(layers)
        require(len(self.inputs) <= 32, "LAYERS_LIMIT", "At most 32 simultaneous media inputs in expanded video graph")
        out = self.chain(canvas, "format=yuv420p")
        return [arg for args in self.inputs for arg in args], out


def sampled_layers(layers, clock):
    for layer in layers:
        for item in layer if isinstance(layer, tuple) else (layer,):
            for curve in item.options.get("animations", []):
                if len(curve["keyframes"]) > 1 and curve["property"] not in {
                    "opacity", "transform.x", "transform.y", "transform.rotation_deg"
                }:
                    return True
            if item.sequence:
                local = item.segments[0].start + clock - item.start
                if sampled_layers(active_layers(item.sequence, local), local):
                    return True
    return False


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
            for highlight in item.options.get("text", {}).get("highlights", []) if not item.options.get("legacy_overlay") else []:
                times.extend(item.start + highlight[key] for key in ("start_ms", "end_ms"))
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
        clock = tl.frame_time(left)
        count = min(span, 8) if sampled_layers(active_layers(tl, clock), clock) else span
        yield from ((pos, min(right, pos + count)) for pos in range(left, right, count))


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


@measured("video_render")
def render_video(tl, project, work, start, end, requested, allow_cpu_fallback=True):
    machine = hardware()
    can_fallback = requested == "auto" and allow_cpu_fallback
    if requested == "cpu" or (can_fallback and not machine["nvenc"]):
        codec = "libx264"
        require(machine["libx264"], "ENCODER_UNAVAILABLE", "FFmpeg needs libx264 for CPU encoding")
        if requested == "auto":
            tl.warn("NVENC_FALLBACK", "NVENC unavailable; CPU encoding selected")
            notice("NVENC unavailable. Using libx264 on CPU.")
    else:
        require(machine["nvenc"], "ENCODER_UNAVAILABLE", "NVENC probe failed; use --encoder cpu")
        codec = "h264_nvenc"
    notice(f"Video encoder ready: {codec}.")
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
        key = digest([__version__, "video-6", machine["ffmpeg"], codec, tl.output, hi-lo, graph.filters,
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
            except CutonautError as error:
                if codec != "h264_nvenc" or not can_fallback or not machine["libx264"] or not any(
                    word in str(error).lower() for word in ("nvenc", "cuda", "initializeencoder")
                ):
                    raise
                tl.warn("NVENC_FALLBACK", "NVENC failed during encoding; retried whole video with libx264")
                notice("NVENC failed during rendering. Retrying with libx264 on CPU.")
                return render_video(tl, project, work, start, end, "cpu")
            backend("video_compositing", "ffmpeg_cpu")
            produced = probe(temporary)["streams"][0].get("nb_frames")
            require(produced is not None and int(produced) == hi - lo, "VIDEO_SEGMENT_QC",
                    f"Frames [{lo},{hi}): produced {produced}, expected {hi-lo}. "
                    f"Active layers: {', '.join(item.id for item in flat)}")
            project.assert_stable()
            temporary.replace(cached)
        rows += [f"file ../../cache/video/{key}.mp4", f"duration {seconds(tl.frame_time(hi-lo))}"]
        notice(f"Video {number}/{len(chunks)}: {hi-start}/{end-start} frames")
    concat.write_text("\n".join(rows) + "\n", encoding="ascii")
    backend("video_output_codec", codec)
    return concat, codec, {"video_hits": hits, "video_built": len(chunks) - hits}
