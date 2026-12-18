"""Project-local checkpoints and maintenance for derived analytics."""
from collections import OrderedDict, defaultdict
from functools import lru_cache
import re
import stat
import shutil
import tempfile
from pathlib import Path

from .common import CutonautError, digest, read_json, write_json
from .media import run

ANALYSIS_CACHES = ("visual", "audio", "asr", "frames", "local")
CACHE_GROUPS = {name: ("analysis", name) for name in (*ANALYSIS_CACHES, "metrics")}
CACHE_GROUPS["validation"] = ("validation",)


@lru_cache(maxsize=1)
def decoder_version():
    return run("ffmpeg", ["-version"], timeout=10)[1]


class Checkpoints:
    def __init__(self, project, refresh=()):
        self.project = project
        self.root = project.root / "cache" / "analysis"
        self.refresh = set(refresh)
        self.stats = defaultdict(lambda: {"hits": 0, "misses": 0})
        self._pcm = OrderedDict()
        self._pcm_bytes = 0

    def pcm(self, entry, stream, start, end, decode):
        """Share bit-identical mono decodes in this operation within a fixed RAM budget."""
        key = (entry["fingerprint"], stream, start, end)
        if key in self._pcm:
            self._pcm.move_to_end(key)
            return self._pcm[key]
        with tempfile.TemporaryDirectory(prefix="analysis-pcm-", dir=self.project.root / "cache") as work:
            signal = decode(entry, stream, start, end, Path(work) / "audio.f32")
        budget = 24 * 1024**2
        if signal.nbytes <= budget:
            while self._pcm_bytes + signal.nbytes > budget:
                _, evicted = self._pcm.popitem(last=False)
                self._pcm_bytes -= evicted.nbytes
            self._pcm[key] = signal
            self._pcm_bytes += signal.nbytes
        return signal

    def json(self, group, parameters, calculate):
        folder = self.root / group / digest([1, decoder_version(), parameters])
        pointer = folder / "current.json"
        if group not in self.refresh and pointer.is_file():
            try:
                version = read_json(pointer)["result"]
                if re.fullmatch(r"[a-f0-9]{64}", version):
                    path = folder / f"{version}.json"
                    data = read_json(path, 32 * 1024**2)
                    if digest(data) == version:
                        self.stats[group]["hits"] += 1
                        return path.relative_to(self.root).as_posix(), data
            except (CutonautError, OSError, TypeError, KeyError):
                pass
        self.stats[group]["misses"] += 1
        data = calculate()
        self.project.assert_stable()
        version = digest(data)
        path = folder / f"{version}.json"
        write_json(path, data)
        write_json(pointer, {"result": version})
        return path.relative_to(self.root).as_posix(), data

    def image_path(self, parameters):
        return self.root / "frames" / (digest([1, decoder_version(), parameters]) + ".jpg")

    def image_available(self, parameters):
        return "frames" not in self.refresh and self.image_path(parameters).is_file()

    def image(self, parameters, target, calculate):
        path = self.image_path(parameters)
        folder = path.parent
        if "frames" not in self.refresh and path.is_file():
            self.stats["frames"]["hits"] += 1
        else:
            self.stats["frames"]["misses"] += 1
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="image-", dir=folder) as work:
                staged = Path(work) / "image.jpg"
                calculate(staged)
                self.project.assert_stable()
                staged.replace(path)
        shutil.copyfile(path, target)


def cache_inventory(project, group=None, max_bytes=None):
    """Prune the oldest generated entries in the selected groups, keeping revision IDs."""
    root = project.root / "cache"
    groups = [group] if group else list(CACHE_GROUPS)
    entries = []
    summary = {key: {"entries": 0, "bytes": 0} for key in groups}
    protected = {project.root.joinpath(entry["path"]).resolve() for entry in project.media.values()}
    for key in groups:
        folder = root.joinpath(*CACHE_GROUPS[key])
        for path in folder.rglob("*"):
            if not path.is_file() or path.suffix not in {".json", ".jpg"}:
                continue
            if (path.resolve() != path or path in protected or
                    getattr(path.stat(follow_symlinks=False), "st_file_attributes", 0) &
                    getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
                continue
            if not (re.fullmatch(r"[a-f0-9]{64}|[0-9]+|current", path.stem)):
                continue
            info = path.stat()
            entries.append((info.st_mtime_ns, path, key, info.st_size))
            summary[key]["entries"] += 1
            summary[key]["bytes"] += info.st_size
    total = sum(row["bytes"] for row in summary.values())
    removed = 0
    if max_bytes is not None:
        for _, path, key, size in sorted(entries):
            if total <= max_bytes and max_bytes != 0:
                break
            path.unlink()
            removed += 1
            total -= size
            summary[key]["entries"] -= 1
            summary[key]["bytes"] -= size
    return {"groups": summary, "bytes": total, "removed_files": removed}

