"""Project-local checkpoints and maintenance for derived analytics."""
from collections import defaultdict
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

    def image(self, parameters, target, calculate):
        folder = self.root / "frames"
        path = folder / (digest([1, decoder_version(), parameters]) + ".jpg")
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

