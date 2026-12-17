import os
import math
import re
import tempfile
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .common import CutonautError, file_hash, identifier, read_json, write_json
from .media import IMAGE_SUFFIXES, MEDIA_SUFFIXES, detect_vfr, probe, summarize


PROJECT_LOCK_NAME = ".cutonaut.lock"
LEGACY_PROJECT_LOCK_NAME = ".crabcut.lock"
PROJECT_LOCK_NAMES = (LEGACY_PROJECT_LOCK_NAME, PROJECT_LOCK_NAME)


def fingerprint_stamp(path):
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino]


class Project:
    def __init__(self, path):
        self.root = Path(path).resolve()
        self.registry = self.root / "project.json"
        if not self.registry.is_file():
            raise CutonautError("PROJECT_NOT_FOUND", f"No project.json at {self.root}")
        self.reload()
        self.checked = {}

    def reload(self):
        self.data = read_json(self.registry, 16 * 1024**2)
        if self.data.get("registry_version") != 1:
            raise CutonautError("PROJECT_VERSION", "Unsupported project registry")

    @classmethod
    def init(cls, path, project_id=None):
        root = Path(path).resolve()
        root.mkdir(parents=True, exist_ok=True)
        with cls.lock_at(root):
            registry = root / "project.json"
            if registry.exists():
                raise CutonautError("PROJECT_EXISTS", f"Project already exists at {root}")
            data = {"registry_version": 1, "project_id": identifier(project_id or "p_" + uuid.uuid4().hex[:12]),
                    "media": {}}
            for name in ("cache", "export", "plans", "compiled", "output"):
                (root / name).mkdir(exist_ok=True)
            write_json(registry, data)
        return cls(root)

    @staticmethod
    @contextmanager
    def lock_at(root):
        # Keep the legacy lock for the entire operation so older engines also see it.
        # Closing the handles releases OS locks, including after process termination.
        with ExitStack() as stack:
            for name in PROJECT_LOCK_NAMES:
                lock = stack.enter_context((root / name).open("a+b"))
                lock.seek(0)
                try:
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as error:
                    raise CutonautError("PROJECT_BUSY", "A Cutonaut command is using this project", exit_code=4) from error
            yield

    @property
    def id(self):
        return self.data["project_id"]

    @property
    def media(self):
        return self.data["media"]

    def register(self, path, kind="source", media_id=None, label=None, streams=None):
        path = Path(path).resolve(strict=True)
        if os.name == "nt" and path.drive.startswith("\\\\"):
            raise CutonautError("MEDIA_LOCATION", "Media registration requires a local Windows path")
        suffixes = {".cube"} if kind == "lut3d" else MEDIA_SUFFIXES
        if not path.is_file() or path.suffix.lower() not in suffixes:
            raise CutonautError("MEDIA_FORMAT", "Expected a supported local media file")
        if any(path.is_relative_to(self.root / folder)
               for folder in ("cache", "compiled", "plans", "output", "export")):
            raise CutonautError("MEDIA_LOCATION", "Register media outside generated project directories")
        if len(self.media) >= 500:
            raise CutonautError("RESOURCE_LIMIT", "Media registry reached its 500-resource limit")
        default = {"source": "s", "image": "img", "video": "vid", "audio": "aud", "lut3d": "lut"}[kind]
        media_id = identifier(media_id or f"{default}_{uuid.uuid4().hex[:8]}")
        if media_id.casefold() in {key.casefold() for key in self.media}:
            raise CutonautError("DUPLICATE_ID", f"Media ID already registered: {media_id}")
        stamp = fingerprint_stamp(path)
        metadata = ({"lut_size": cube_size(path), "streams": [], "duration_ms": None} if kind == "lut3d"
                    else summarize(probe(path), kind == "image"))
        video = [s for s in metadata["streams"] if s["kind"] == "video"]
        audio = [s["stream_index"] for s in metadata["streams"] if s["kind"] == "audio"]
        if ((kind in {"video", "image"} and not video) or (kind == "audio" and not audio)
                or (kind == "source" and not (audio or video))):
            raise CutonautError("INVALID_MEDIA_KIND", f"No compatible stream for {kind}")
        if kind == "image" and path.suffix.lower() not in IMAGE_SUFFIXES:
            raise CutonautError("INVALID_MEDIA_KIND", "Static image requires an image file")
        if kind in {"source", "video"}:
            for stream in video:
                if stream["variable_fps"] is None:
                    stream["variable_fps"] = detect_vfr(path, stream["stream_index"])
        if kind not in {"image", "lut3d"} and not metadata["duration_ms"]:
            raise CutonautError("MEDIA_DURATION", "No positive media duration was reported")
        if streams is not None and (len(set(streams)) != len(streams) or not set(streams) <= set(audio)):
            raise CutonautError("UNKNOWN_STREAM", "Select distinct audio stream indices reported by ffprobe")
        if label is not None and not 1 <= len(label) <= 300:
            raise CutonautError("MEDIA_LABEL", "Label must contain between 1 and 300 characters")
        fingerprint = file_hash(path)
        if fingerprint_stamp(path) != stamp:
            raise CutonautError("MEDIA_CHANGED", "Media changed during registration")
        if any(Path(entry["path"]) == path and entry["fingerprint"] == fingerprint for entry in self.media.values()):
            raise CutonautError("DUPLICATE_MEDIA", "This path and fingerprint are already registered")
        entry = {"id": media_id, "kind": kind, "label": label or media_id, "path": str(path),
                 "fingerprint": fingerprint, "stamp": stamp, "metadata": metadata,
                 "audio_streams": audio[:1] if streams is None else list(streams)}
        self.media[media_id] = entry
        write_json(self.registry, self.data)
        return self.public(entry)

    @staticmethod
    def public(entry):
        return {key: value for key, value in entry.items() if key not in {"path", "stamp"}}

    def resource(self, media_id, kinds, path=""):
        entry = self.media.get(media_id)
        if entry is None or entry["kind"] not in kinds:
            raise CutonautError("UNKNOWN_RESOURCE", f"Expected {', '.join(kinds)} ID, got {media_id}", path)
        if media_id not in self.checked:
            try:
                stamp = fingerprint_stamp(entry["path"])
                if stamp != entry["stamp"]:
                    if file_hash(entry["path"]) != entry["fingerprint"] or fingerprint_stamp(entry["path"]) != stamp:
                        raise CutonautError("MEDIA_CHANGED", f"Registered media changed: {media_id}", path)
            except OSError as error:
                raise CutonautError("MEDIA_UNAVAILABLE", f"Registered media unavailable: {media_id}", path) from error
            self.checked[media_id] = stamp
        return entry

    def assert_stable(self):
        for key, stamp in self.checked.items():
            try:
                unchanged = fingerprint_stamp(self.media[key]["path"]) == stamp
            except OSError:
                unchanged = False
            if not unchanged:
                raise CutonautError("MEDIA_CHANGED", f"Registered media changed while the command was running: {key}")

    def redact(self, text, extras=()):
        paths = {Path(row["path"]): f"[{row['id']}]" for row in self.media.values()}
        paths.update({Path(path): "[local output]" for path in extras})
        paths[self.root] = "[project]"
        for path, replacement in sorted(paths.items(), key=lambda row: len(str(row[0])), reverse=True):
            spellings = sorted({str(path), path.as_posix()}, key=len, reverse=True)
            for spelling in spellings:
                text = re.sub(re.escape(spelling), lambda _: replacement, text,
                              flags=re.IGNORECASE if os.name == "nt" else 0)
        return text

    def safe_output(self, target):
        target = Path(target).resolve()
        if os.name == "nt" and target.drive.startswith("\\\\"):
            raise CutonautError("OUTPUT_LOCATION", "Output must use a local Windows path")
        project_files = [self.registry, *(self.root / name for name in PROJECT_LOCK_NAMES)]
        if any(target == path.resolve() or
               (target.is_file() and path.is_file() and target.samefile(path))
               for path in project_files):
            raise CutonautError("PROTECTED_OUTPUT", "Cannot overwrite project registry or lock files")
        protected = set()
        for row in self.media.values():
            source = Path(row["path"])
            protected.add(source.resolve())
            if target.is_file() and source.is_file() and target.samefile(source):
                raise CutonautError("PROTECTED_OUTPUT", "Output aliases registered media")
        if target in protected:
            raise CutonautError("PROTECTED_OUTPUT", "Cannot overwrite registered media")
        return target

    def analysis(self, analysis_id):
        path = self.root / "cache" / "analysis" / "manifests" / (identifier(analysis_id) + ".json")
        if not path.is_file():
            raise CutonautError("UNKNOWN_ANALYSIS", f"No saved analysis named {analysis_id}", "/analysis_id")
        return read_json(path, 16 * 1024**2)

    def bind(self, doc):
        if doc["project_id"] != self.id:
            raise CutonautError("WRONG_PROJECT", f"Expected project_id {self.id}", "/project_id")
        return self.analysis(doc["analysis_id"])

    def workspace(self):
        return tempfile.TemporaryDirectory(prefix="render-", dir=self.root / "cache")


def stream_of(entry, kind, index=None, path=""):
    for stream in entry["metadata"]["streams"]:
        if stream["kind"] == kind and (index is None or index == stream["stream_index"]):
            return stream
    raise CutonautError("UNKNOWN_STREAM", f"No {kind} stream {index} in {entry['id']}", path)


def cube_size(path):
    with path.open("rb") as file:
        data = file.read(4 * 1024**2 + 1)
    if len(data) > 4 * 1024**2:
        raise CutonautError("LUT_LIMIT", "Cube LUT exceeds 4 MiB")
    try:
        size = 0
        rows = 0
        for line in data.decode("utf-8-sig").splitlines():
            values = line.partition("#")[0].split()
            if not values or values[0] == "TITLE":
                continue
            if values[0] == "LUT_3D_SIZE" and len(values) == 2 and not size:
                size = int(values[1])
                if not 2 <= size <= 33:
                    raise ValueError("Cube grid must be 2..33")
                continue
            if values[0] in {"DOMAIN_MIN", "DOMAIN_MAX"} and len(values) == 4:
                if tuple(map(float, values[1:])) != ((0.,)*3 if values[0] == "DOMAIN_MIN" else (1.,)*3):
                    raise ValueError("Cube must use RGB domain 0..1")
                continue
            if not size or len(values) != 3 or not all(math.isfinite(float(x)) and 0 <= float(x) <= 1 for x in values):
                raise ValueError("Invalid RGB row in cube")
            rows += 1
        if not size or rows != size**3:
            raise ValueError("Cube row count differs from LUT_3D_SIZE cubed")
        return size
    except (ValueError, UnicodeError) as error:
        raise CutonautError("INVALID_LUT", str(error)) from error
