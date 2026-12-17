import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from dataclasses import asdict

import numpy as np

from .media import configure_cuda_dlls


def load_model(path, device, compute):
    from faster_whisper import WhisperModel

    return WhisperModel(str(path), device=device, compute_type=compute, cpu_threads=4, num_workers=1,
                        local_files_only=True)


def infer_model(model, samples, language, prompt, probe):
    options = {"vad_filter": False, "beam_size": 1, "max_new_tokens": 8,
               "no_speech_threshold": None} if probe else {"vad_filter": True, "beam_size": 3}
    segments, info = model.transcribe(samples, language=language, initial_prompt=prompt,
                                      word_timestamps=True, **options)
    return [asdict(segment) for segment in segments], info.language


def close_process(process, stderr):
    try:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    finally:
        process.stdout.close()
        stderr.close()


class CudaWorker:
    def __init__(self, path, language, prompt, compute):
        self.stderr = tempfile.TemporaryFile()
        try:
            self.process = subprocess.Popen([sys.executable, "-m", "cutonaut.asr_worker"],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr)
        except BaseException:
            self.stderr.close()
            raise
        self.cleanup = weakref.finalize(self, close_process, self.process, self.stderr)
        try:
            self.request({"path": str(path), "language": language, "prompt": prompt, "compute": compute}, timeout=150)
        except BaseException:
            self.close()
            raise

    def request(self, command, samples=None, timeout=900):
        process = self.process
        try:
            process.stdin.write(json.dumps(command, ensure_ascii=False).encode("utf-8") + b"\n")
            if samples is not None:
                process.stdin.write(samples.tobytes())
            process.stdin.flush()
        except BrokenPipeError:
            raise self.diagnostic() from None
        replies = queue.SimpleQueue()
        threading.Thread(target=lambda: replies.put(process.stdout.readline()), daemon=True).start()
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    reply = replies.get(timeout=.25)
                    break
                except queue.Empty:
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"CUDA ASR did not respond within {timeout}s") from None
        except BaseException:
            self.close()
            raise
        if not reply:
            raise self.diagnostic()
        result = json.loads(reply)
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def diagnostic(self):
        try:
            code = self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            code = None
        self.stderr.seek(0, os.SEEK_END)
        self.stderr.seek(max(0, self.stderr.tell() - 1500))
        message = self.stderr.read().decode("utf-8", errors="replace").strip()
        if not message and code is not None:
            message = f"Native ASR worker exited with 0x{code & 0xFFFFFFFF:08X}; check CUDA 12 cuBLAS and cuDNN 9 DLLs"
        return RuntimeError(message or "CUDA ASR worker closed its response pipe")

    def transcribe(self, samples, probe):
        samples = np.ascontiguousarray(samples, dtype="<f4")
        result = self.request({"samples": len(samples), "probe": probe}, samples, timeout=60 if probe else 900)
        return result["segments"], result["language"]

    def close(self):
        self.cleanup()


def serve():
    source, output = sys.stdin.buffer, sys.stdout.buffer

    def reply(result):
        output.write(json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n")
        output.flush()

    try:
        init = json.loads(source.readline())
        configure_cuda_dlls()
        model = load_model(init["path"], "cuda", init["compute"])
        reply({"ready": True})
        while line := source.readline():
            spec = json.loads(line)
            length = spec["samples"] * 4
            data = source.read(length)
            if len(data) != length:
                break
            rows, language = infer_model(model, np.frombuffer(data, dtype="<f4"), init["language"],
                                         init["prompt"], spec["probe"])
            reply({"segments": rows, "language": language})
    except Exception as error:
        reply({"error": str(error)})
        os._exit(3)
    # This subprocess owns all native CUDA memory. The OS can reclaim it without
    # executing third-party process-exit handlers after the last result is flushed.
    os._exit(0)


if __name__ == "__main__":
    serve()
