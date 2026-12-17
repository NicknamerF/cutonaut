import os
from pathlib import Path

from .common import CutonautError


MODEL_REPOS = {
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "small": "Systran/faster-whisper-small",
    "base": "Systran/faster-whisper-base",
    "tiny": "Systran/faster-whisper-tiny",
}
MODEL_FILES = ("model.bin", "config.json", "tokenizer.json")


def missing_model_files(path):
    return [name for name in MODEL_FILES if not (Path(path) / name).is_file()]


def model_cache():
    home = Path(os.environ.get("HF_HOME", Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "huggingface"))
    return Path(os.environ.get("HF_HUB_CACHE", os.environ.get("HUGGINGFACE_HUB_CACHE", home / "hub")))


def cached_models(cache):
    found = {}
    for name, repo in MODEL_REPOS.items():
        root = cache / ("models--" + repo.replace("/", "--"))
        candidates = sorted((root / "snapshots").glob("*"), reverse=True)
        try:
            ref = (root / "refs" / "main").read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            ref = ""
        if ref.isalnum():
            candidates.insert(0, root / "snapshots" / ref)
        if path := next((p for p in candidates if not missing_model_files(p)), None):
            found[name] = path.resolve()
    return found


def local_model():
    if value := os.environ.get("CUTONAUT_ASR_MODEL", os.environ.get("CRABCUT_ASR_MODEL")):
        return Path(value)
    return next(iter(cached_models(model_cache()).values()), None)


def prepare_model(name, allow_download=False):
    cache = model_cache()
    path = cached_models(cache).get(name)
    if path:
        return path
    if not allow_download:
        raise CutonautError("ASR_MODEL_REQUIRED", f"{name} is absent from {cache}. Supply local weights with --model "
                            "or authorize prepare-asr --allow-download.", exit_code=3)
    try:
        from faster_whisper.utils import download_model
    except ImportError as error:
        raise CutonautError("ASR_NOT_INSTALLED", "Install cutonaut[asr] before preparing a model", exit_code=3) from error
    try:
        path = Path(download_model(MODEL_REPOS[name], cache_dir=str(cache)))
    except (OSError, RuntimeError, ValueError) as error:
        raise CutonautError("ASR_MODEL_DOWNLOAD", str(error), exit_code=3) from error
    if missing := missing_model_files(path):
        raise CutonautError("ASR_MODEL_REQUIRED", f"{path} is missing {', '.join(missing)}", exit_code=3)
    return path.resolve()
