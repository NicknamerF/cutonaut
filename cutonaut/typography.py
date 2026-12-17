"""Rasterize styled CEP text without interpreting user content as markup."""
from decimal import Decimal, ROUND_HALF_UP, localcontext
from functools import lru_cache
from itertools import groupby, pairwise

from PIL import Image, ImageDraw, ImageFont
from uniseg.graphemecluster import grapheme_cluster_boundaries

from .timeline import require


def counter_text(counter, value):
    with localcontext() as context:
        context.prec = 48
        if hasattr(value, "numerator"):
            number = Decimal(value.numerator) / Decimal(value.denominator)
        else:
            number = Decimal(str(value))
        places = counter.get("decimals", 0)
        rounded = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    if not rounded:
        rounded = abs(rounded)
    spec = f",.{places}f" if counter.get("grouping") else f".{places}f"
    return counter.get("prefix", "") + format(rounded, spec).replace(",", "\u00a0") + counter.get("suffix", "")


@lru_cache(maxsize=64)
def sized_font(path, size):
    return ImageFont.truetype(str(path), size)


def rasterize(payload, content, width, height, canvas_height, local, font, bold_font, item_id):
    size = max(6, round(canvas_height * payload.get("size_rel", .045)))
    outline = round(canvas_height * payload.get("outline_rel", .002))
    style = (payload.get("color", "#FFFFFF"), size, False)
    boundaries = list(grapheme_cluster_boundaries(content))
    visible = int(max(0, len(boundaries)-1) * payload.get("reveal_fraction", 1))
    spans = payload.get("spans", [])
    highlights = [row for row in payload.get("highlights", []) if row["start_ms"] <= local < row["end_ms"]]
    image = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(image)

    def format_cluster(index):
        span = next((row for row in spans if row["start_char"] <= index < row["end_char"]), {})
        fill = span.get("color", style[0])
        for row in highlights:
            if row["start_char"] <= index < row["end_char"]:
                fill = row["color"]
        return fill, max(6, round(size * span.get("size_scale", 1))), span.get("bold", False)

    def runs(line):
        for (fill, points, bold), parts in groupby(line, key=lambda row: row[1]):
            letters = list(parts)
            text = "".join(row[0] for row in letters)
            face = sized_font(bold_font if bold else font, points)
            yield text, fill, face, draw.textlength(text, font=face), letters

    def advance(line):
        return sum(row[3] for row in runs(line))

    lines = [[]]
    for index, (start, end) in enumerate(pairwise(boundaries)):
        text = content[start:end]
        if text in ("\n", "\r\n"):
            lines.append([])
            continue
        entry = (text.replace("\t", "    "), format_cluster(start), index < visible)
        lines[-1].append(entry)
        if advance(lines[-1]) + 2*outline <= width:
            continue
        split = next((i for i in range(len(lines[-1])-1, 0, -1) if lines[-1][i-1][0] == " "),
                     len(lines[-1])-1)
        if split:
            previous, following = lines[-1][:split], lines[-1][split:]
            lines[-1] = previous
            lines.append(following)

    default_metrics = sized_font(font, size).getmetrics()
    rows = []
    for line in lines:
        segments = list(runs(line))
        metrics = [segment[2].getmetrics() for segment in segments] or [default_metrics]
        ascent, descent = (max(values) for values in zip(*metrics))
        row_width = sum(segment[3] for segment in segments)
        require(row_width + 2*outline <= width, "TEXT_LAYOUT", f"Text {item_id} exceeds its box width")
        rows.append((segments, ascent, descent, row_width))
    total = sum(ascent + descent for _, ascent, descent, _ in rows)
    require(total + 2*outline <= height, "TEXT_LAYOUT", f"Text {item_id} exceeds its box height")
    top = (height-total)/2
    align = payload.get("align", "center")
    for segments, ascent, descent, row_width in rows:
        x = {"left": outline, "center": (width-row_width)/2, "right": width-row_width-outline}[align]
        for _, fill, face, length, letters in segments:
            visible_text = "".join(row[0] for row in letters if row[2])
            if visible_text:
                draw.text((x, top+ascent), visible_text, font=face, fill=fill, anchor="ls",
                          stroke_width=outline, stroke_fill=payload.get("outline_color", "#000000"))
            x += length
        top += ascent + descent
    return image
