"""Opt-in wall-clock and resource measurements for a local pipeline invocation."""

import os
import shutil
import subprocess
import time
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps


_active = ContextVar("cutonaut_performance", default=None)


def peak_rss():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                        *[(name, ctypes.c_size_t) for name in (
                            "peak_working_set", "working_set", "quota_peak_paged", "quota_paged",
                            "quota_peak_nonpaged", "quota_nonpaged", "pagefile", "peak_pagefile")]]

        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi")
        query = psapi.GetProcessMemoryInfo
        query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        query.restype = wintypes.BOOL
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        value = counters.peak_working_set if query(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb) else None
        return {"python_peak_rss_bytes": value}
    try:
        import resource
    except ImportError:
        return {"python_peak_rss_bytes": None}
    import sys

    unit = 1 if sys.platform == "darwin" else 1024
    return {"python_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit,
            "completed_child_peak_rss_bytes": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * unit}


class PipelineProfile:
    def __init__(self):
        self.stages = defaultdict(lambda: {"calls": 0, "wall_s": 0.})
        self.backends = defaultdict(set)
        self.worker_vram = None
        self.sampled_worker = None

    def __enter__(self):
        self.started = time.perf_counter()
        self.token = _active.set(self)
        return self

    def __exit__(self, *_):
        self.elapsed = time.perf_counter() - self.started
        _active.reset(self.token)

    def report(self):
        return {"elapsed_s": round(self.elapsed, 6),
                "stages": {name: {**row, "wall_s": round(row["wall_s"], 6)} for name, row in self.stages.items()},
                "backends": {name: sorted(values) for name, values in self.backends.items()},
                "memory": {**peak_rss(), **({"cuda_asr_worker_vram_sample_mib": self.worker_vram}
                                            if self.sampled_worker is not None else {})}}


@contextmanager
def stage(name):
    profile = _active.get()
    if profile is None:
        yield
        return
    start = time.perf_counter()
    try:
        yield
    finally:
        entry = profile.stages[name]
        entry["calls"] += 1
        entry["wall_s"] += time.perf_counter() - start


def measured(name):
    def decorate(function):
        @wraps(function)
        def run(*args, **kwargs):
            if _active.get() is None:
                return function(*args, **kwargs)
            with stage(name):
                return function(*args, **kwargs)
        return run
    return decorate


def backend(stage_name, value):
    if (profile := _active.get()) is not None:
        profile.backends[stage_name].add(value)


def sample_asr_vram(pid):
    profile = _active.get()
    if profile is None or profile.sampled_worker == pid:
        return
    profile.sampled_worker = pid
    if not shutil.which("nvidia-smi"):
        return
    try:
        info = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_gpu_memory",
                               "--format=csv,noheader,nounits"], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=2, check=False)
        for line in info.stdout.decode("ascii", errors="ignore").splitlines():
            fields = line.split(",")
            if len(fields) == 2 and fields[0].strip() == str(pid) and fields[1].strip().isdigit():
                profile.worker_vram = max(profile.worker_vram or 0, int(fields[1]))
    except (OSError, subprocess.TimeoutExpired):
        pass
