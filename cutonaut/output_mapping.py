"""Map compiled output intervals to registered media without rounding the clocks."""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction


@dataclass
class SourceSpan:
    kind: str
    item: object
    path: tuple
    segment: object
    origin: Fraction
    start: Fraction
    end: Fraction
    media_start: Fraction
    media_end: Fraction

    @property
    def media_id(self):
        return self.item.entry["id"]

    @property
    def bounds(self):
        return sorted((self.media_start, self.media_end))

    def output_at(self, source):
        if self.segment.rate == self.segment.to_rate:
            return self.origin + (source - self.segment.start) / self.segment.rate
        lo, hi = self.start - self.origin, self.end - self.origin
        for _ in range(40):
            mid = (lo + hi) / 2
            if (self.segment.at(mid) < source) == (self.media_start < self.media_end):
                lo = mid
            else:
                hi = mid
        return self.origin + (lo + hi) / 2

    def document(self):
        return {
            "kind": self.kind, "item_path": list(self.path), "media_id": self.media_id,
            "media_kind": self.item.entry["kind"], "stream_indices": list(self.item.streams),
            "output_start_ms": float(self.start), "output_end_ms": float(self.end),
            "source_start_ms": float(self.media_start), "source_end_ms": float(self.media_end),
        }


def walk(tl, kind, low, high, offset=Fraction(0), path=()):
    for track in getattr(tl, kind):
        for item in track.items:
            if kind == "audio" and not item.streams and not item.sequence:
                continue
            origin = offset + item.start
            ancestry = (*path, item.id)
            for segment in item.segments:
                start, end = max(low, origin), min(high, origin + segment.duration)
                if start < end:
                    left, right = segment.at(start - origin), segment.at(end - origin)
                    if item.sequence:
                        yield from walk(item.sequence, kind, start, end, origin - segment.start, ancestry)
                    elif item.entry:
                        yield SourceSpan(kind, item, ancestry, segment, origin, start, end, left, right)
                origin += segment.duration


def source_map(tl, low, high):
    return [span for kind in ("video", "audio") for span in walk(tl, kind, low, high)]


def cut_frames(tl, spans):
    changes = defaultdict(set)
    last = tl.frame(tl.duration)
    for span in spans:
        for clock in (span.start, span.end):
            frame = tl.frame(clock)
            if 0 < frame < last:
                changes[frame].add(span.kind)
    return [{"frame": frame, "at_ms": float(tl.frame_time(frame)), "kinds": sorted(kinds)}
            for frame, kinds in sorted(changes.items())]
