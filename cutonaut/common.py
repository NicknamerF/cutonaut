import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


class CutonautError(Exception):
    def __init__(self, code, message, path="", exit_code=2):
        super().__init__(message)
        self.code = code
        self.path = path
        self.exit_code = exit_code

    def diagnostic(self):
        return {"severity": "error", "code": self.code, "path": self.path, "message": str(self)}


@contextmanager
def publication(target, action):
    try:
        yield
    except OSError as error:
        # Keep the OS error code and reason, without exposing temporary paths.
        code = getattr(error, "winerror", None) or error.errno
        detail = f"{error.strerror or str(error)} (OS error {code})" if code else str(error)
        raise CutonautError("OUTPUT_PUBLICATION", f"Cannot {action} {target.name}: {detail}", exit_code=3) from error


def notice(message):
    print(message, file=sys.stderr, flush=True)


def pointer(parts):
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value) or value.upper() in {
        "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)), *(f"LPT{i}" for i in range(10))
    }:
        raise CutonautError("INVALID_ID", f"Invalid or reserved identifier: {value!r}")
    return value


def read_json(path, limit=2 * 1024**2):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError(f"Duplicate key: {key}")
            result[key] = value
        return result

    def reject_number(value):
        raise ValueError(f"Nonfinite number: {value}")

    def finite_float(value):
        number = float(value)
        return number if abs(number) != float("inf") else reject_number(value)

    def check(value, depth=0):
        if depth > 32:
            raise ValueError("JSON nesting exceeds 32")
        if isinstance(value, dict):
            for key, item in value.items():
                key.encode("utf-8")
                check(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                check(item, depth + 1)
        elif isinstance(value, str):
            value.encode("utf-8")

    try:
        with Path(path).open("rb") as file:
            raw = file.read(limit + 1)
        if len(raw) > limit:
            raise ValueError(f"JSON exceeds {limit} bytes")
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs,
                          parse_constant=reject_number, parse_float=finite_float)
        check(data)
        return data
    except (OSError, ValueError, RecursionError) as error:
        raise CutonautError("INVALID_JSON", str(error)) from error


def stable_json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(stable_json(data).encode("utf-8")).hexdigest()


def file_hash(path):
    with Path(path).open("rb") as file:
        return "sha256:" + hashlib.file_digest(file, "sha256").hexdigest()


def atomic_text(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                     prefix=".cutonaut-", delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            file.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, data):
    atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def timestamp(ms, sep="."):
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{sep}{ms:03}"
