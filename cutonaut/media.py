import functools
import importlib.util
import json
import os
import shutil
import site
import subprocess
import sysconfig
from fractions import Fraction
from pathlib import Path

from .common import CutonautError
from .performance import measured


LOCAL_PROTOCOLS = "file,pipe"
LOCAL_MEDIA_FORMATS = ("mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts,gif,image2,"
                       "png_pipe,jpeg_pipe,bmp_pipe,webp_pipe,tiff_pipe,wav,aac,flac,mp3,ogg,aiff")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
MEDIA_SUFFIXES = IMAGE_SUFFIXES | {
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".gif", ".m4v", ".mts", ".m2ts",
    ".wav", ".m4a", ".aac", ".flac", ".mp3", ".ogg", ".opus", ".aiff", ".aif",
}


def seconds(ms):
    return f"{float(ms) / 1000:.9f}"


def run(program, args, *, cwd=None, timeout=None, check=True):
    if not shutil.which(program):
        raise CutonautError("MISSING_TOOL", f"{program} was not found on PATH", exit_code=3)
    with subprocess.Popen([program, *map(str, args)], cwd=cwd, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            process.kill()
            process.communicate()
            raise CutonautError("MEDIA_TIMEOUT", f"{program} did not finish its probe within {timeout}s", exit_code=3) from error
        except BaseException:
            process.kill()
            process.communicate()
            raise
        out = stdout.decode("utf-8", errors="replace")
        err = stderr.decode("utf-8", errors="replace")
        if check and process.returncode:
            raise CutonautError("MEDIA_PROCESS_FAILED", f"{program}: {err.strip()[-2600:]}", exit_code=3)
        return process.returncode, out, err


@measured("ffmpeg")
def ffmpeg(args, *, cwd=None, level="error", check=True, timeout=None):
    return run("ffmpeg", ["-hide_banner", "-nostdin", "-loglevel", level, "-y",
                          "-filter_complex_threads", "2", "-filter_threads", "2", *args],
               cwd=cwd, check=check, timeout=timeout)


def media_input(path, seek_ms=0):
    seek = ["-ss", seconds(seek_ms)] if seek_ms else []
    return ["-protocol_whitelist", LOCAL_PROTOCOLS, "-format_whitelist", LOCAL_MEDIA_FORMATS,
            "-threads", "2", *seek, "-i", path]


@measured("ffprobe")
def probe(path):
    _, raw, _ = run("ffprobe", ["-v", "error", "-protocol_whitelist", LOCAL_PROTOCOLS,
                               "-format_whitelist", LOCAL_MEDIA_FORMATS,
                               "-show_format", "-show_streams", "-of", "json", path])
    return json.loads(raw)


def value_fraction(value, default=0):
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError):
        return Fraction(default)


def duration_tag(value):
    try:
        hours, minutes, seconds_part = value.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + Fraction(seconds_part)
    except (AttributeError, ValueError, ZeroDivisionError):
        return None


def detect_vfr(path, index):
    _, raw, _ = run("ffprobe", ["-v", "error", "-protocol_whitelist", LOCAL_PROTOCOLS,
                               "-format_whitelist", LOCAL_MEDIA_FORMATS,
                               "-select_streams", str(index), "-read_intervals", "%+#240",
                               "-show_packets", "-show_entries", "packet=pts_time", "-of", "json", path])
    times = sorted({Fraction(packet["pts_time"]) for packet in json.loads(raw).get("packets", [])
                    if packet.get("pts_time", "N/A") != "N/A"})
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    return True if gaps and max(gaps) - min(gaps) > Fraction(1, 1000) else None


def summarize(raw, still=False):
    info = raw["format"]
    start = value_fraction(info.get("start_time"))
    streams = raw["streams"]
    duration = value_fraction(info.get("duration"))
    result = []
    for stream in streams:
        kind = stream["codec_type"]
        if kind not in {"video", "audio"} or stream.get("disposition", {}).get("attached_pic"):
            continue
        stream_start = value_fraction(stream.get("start_time"), start)
        time_base = value_fraction(stream.get("time_base"))
        start_pts = stream.get("start_pts")
        if start_pts is not None and time_base:
            stream_start = int(start_pts) * time_base
        length = value_fraction(stream.get("duration"))
        if stream.get("duration_ts") is not None and time_base:
            length = int(stream["duration_ts"]) * time_base
        if not length and "matroska" in info.get("format_name", ""):
            end_pts = duration_tag(stream.get("tags", {}).get("DURATION"))
            if end_pts is not None and end_pts > stream_start:
                length = end_pts - stream_start
        row = {"stream_index": stream["index"], "kind": kind, "codec": stream.get("codec_name"),
               "offset_ms": round((stream_start - start) * 1000), "start_pts": start_pts,
               "time_base": stream.get("time_base"),
               "start_seconds": str(stream_start), "duration_ms": round(length * 1000) if length else None}
        if kind == "video":
            fps = value_fraction(stream.get("avg_frame_rate"), 0)
            rate = value_fraction(stream.get("r_frame_rate"), 0)
            rotation = next((side["rotation"] for side in stream.get("side_data_list", [])
                             if "rotation" in side), 0)
            width, height = stream["width"], stream["height"]
            sar = value_fraction(stream.get("sample_aspect_ratio", "1:1").replace(":", "/"), 1) or 1
            width = max(1, round(width * sar))
            if abs(rotation) % 180 == 90:
                width, height = height, width
            row.update(display_width=width, display_height=height, fps_num=fps.numerator,
                       fps_den=fps.denominator, variable_fps=True if fps and rate and fps != rate else None,
                       rotation_deg=rotation, color_transfer=stream.get("color_transfer"),
                       color_primaries=stream.get("color_primaries"), color_space=stream.get("color_space"),
                       color_range=stream.get("color_range"))
        else:
            row.update(channels=stream["channels"], sample_rate_hz=int(stream["sample_rate"]),
                       channel_layout=stream.get("channel_layout"))
        result.append(row)
    stream_end = max((Fraction((s["duration_ms"] or 0) + s["offset_ms"], 1000)
                      for s in result if s["duration_ms"]), default=0)
    if not duration or (start > 0 and "matroska" in info.get("format_name", "") and stream_end):
        duration = stream_end
    return {"duration_ms": None if still else round(duration * 1000),
            "start_seconds": str(start), "format": info.get("format_name"), "streams": result}


CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll")


def cuda_dll_dirs():
    configured = os.environ.get("CUTONAUT_CUDA_DLL_DIRS", os.environ.get("CRABCUT_CUDA_DLL_DIRS", ""))
    explicit = [Path(path).resolve() for path in configured.split(os.pathsep) if path]
    sites = [sysconfig.get_path("purelib")]
    if site.ENABLE_USER_SITE:
        sites.append(site.getusersitepackages())
    local = [Path(base) / "nvidia" / key / "bin" for base in sites
             for key in ("cudnn", "cublas", "cuda_nvrtc")]
    return list(dict.fromkeys([*explicit, *local]))


def cuda_dll_inventory():
    if os.name != "nt":
        return None
    folders = cuda_dll_dirs()
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    search = [*folders, system, *(Path(p) for p in os.get_exec_path() if p)]
    libraries = {dll: next((str(path / dll) for path in search if (path / dll).is_file()), None)
                 for dll in CUDA_DLLS}
    return {"directories": [str(path) for path in folders], "libraries": libraries,
            "missing": [dll for dll, path in libraries.items() if path is None]}


@functools.lru_cache(maxsize=1)
def configure_cuda_dlls():
    if os.name != "nt":
        return ()
    import ctypes

    inventory = cuda_dll_inventory()
    if inventory["missing"]:
        raise RuntimeError("Missing CUDA libraries: " + ", ".join(inventory["missing"]))
    folders = [folder for folder in cuda_dll_dirs() if folder.is_dir()]
    handles = [os.add_dll_directory(str(folder)) for folder in folders]
    os.environ["PATH"] = os.pathsep.join([*map(str, folders), os.environ.get("PATH", "")])
    for dll, path in inventory["libraries"].items():
        try:
            handles.append(ctypes.WinDLL(path))
        except OSError as error:
            raise OSError(f"Cannot load {dll} from {path}: {error}") from error
    return tuple(handles)


@functools.lru_cache(maxsize=1)
def hardware():
    result = {"ffmpeg": None, "ffprobe": None, "gpus": [], "nvenc": False, "libx264": False,
              "asr_installed": bool(importlib.util.find_spec("faster_whisper") and
                                    importlib.util.find_spec("ctranslate2")),
              "cuda_devices": 0, "filters": []}
    for name in ("ffmpeg", "ffprobe"):
        if shutil.which(name):
            _, version, _ = run(name, ["-version"], timeout=10)
            result[name] = version.splitlines()[0]
    if result["ffmpeg"]:
        _, listing, _ = run("ffmpeg", ["-hide_banner", "-filters"], timeout=10)
        result["filters"] = [cols[1] for line in listing.splitlines() if len(cols := line.split()) >= 4
                             and len(cols[0]) == 3 and set(cols[0]) <= set("TSC.")]
        for key, codec in (("nvenc", "h264_nvenc"), ("libx264", "libx264")):
            code, _, error = ffmpeg(["-f", "lavfi", "-i", "color=s=320x320:r=30",
                                     "-frames:v", "1", "-c:v", codec, "-f", "null", "-"],
                                    check=False, timeout=15)
            result[key] = code == 0
            if code:
                result[key + "_diagnostic"] = error.strip().splitlines()[0] if error else "Probe failed"
    if shutil.which("nvidia-smi"):
        code, output, _ = run("nvidia-smi", ["--query-gpu=name,memory.total,driver_version",
                                            "--format=csv,noheader,nounits"], check=False, timeout=10)
        if code == 0:
            for line in output.splitlines():
                name, memory, driver = (part.strip() for part in line.split(",", 2))
                result["gpus"].append({"name": name, "memory_mib": int(memory), "driver": driver})
    if result["asr_installed"]:
        try:
            import ctranslate2
            result["cuda_devices"] = ctranslate2.get_cuda_device_count()
            if result["cuda_devices"]:
                result["cuda_compute_types"] = sorted(ctranslate2.get_supported_compute_types("cuda"))
        except (ImportError, OSError, RuntimeError) as error:
            result["cuda_diagnostic"] = str(error)
    return result
