from pathlib import Path
from unittest.mock import patch

import pytest

from cutonaut import asr_environment
from cutonaut.analysis import Transcriber, verify_asr
from cutonaut.common import CutonautError


@pytest.fixture
def model(tmp_path):
    for name in asr_environment.MODEL_FILES:
        (tmp_path / name).touch()
    return tmp_path


@pytest.mark.parametrize(("device", "allow"), [("auto", False), ("cuda", True)])
def test_asr_probe_does_not_switch_to_cpu_without_auto_permission(model, device, allow):
    with patch("cutonaut.analysis.CudaWorker") as worker, patch("cutonaut.analysis.load_model") as cpu:
        worker.return_value.transcribe.side_effect = RuntimeError("Missing cublas64_12.dll")
        with pytest.raises(CutonautError, match="cublas64_12.dll"):
            verify_asr(model, device, allow)
        worker.return_value.transcribe.assert_called_once()
        worker.return_value.close.assert_called_once()
        cpu.assert_not_called()


def test_asr_preflight_probes_cpu_when_auto_fallback_is_allowed(model):
    with patch("cutonaut.analysis.CudaWorker", side_effect=RuntimeError("Missing cublas64_12.dll")), \
            patch("cutonaut.analysis.load_model") as cpu, patch("cutonaut.analysis.infer_model") as infer:
        result = verify_asr(model, "auto", True)
        assert result["device"] == "cpu"
        assert result["compute_type"] == "int8"
        assert "cublas64_12.dll" in result["fallback_reason"]
        cpu.assert_called_once_with(model, "cpu", "int8")
        assert infer.call_args.args[-1] is True


def test_asr_does_not_change_backends_after_preflight(model):
    with patch("cutonaut.analysis.CudaWorker") as worker, patch("cutonaut.analysis.load_model") as cpu:
        worker.return_value.transcribe.side_effect = [((), "en"), RuntimeError("CUDA out of memory")]
        transcriber = Transcriber(model, "auto", "en", None, True)
        try:
            with pytest.raises(CutonautError, match="CUDA out of memory"):
                transcriber.transcribe([])
        finally:
            transcriber.close()
        cpu.assert_not_called()


def test_prepare_asr_uses_only_complete_local_snapshot_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    snapshot = tmp_path / "models--Systran--faster-whisper-tiny" / "snapshots" / "abcdef"
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").touch()
    with pytest.raises(CutonautError, match="absent"):
        asr_environment.prepare_model("tiny")
    for name in ("config.json", "tokenizer.json"):
        (snapshot / name).touch()
    assert asr_environment.prepare_model("tiny") == snapshot


def test_cuda_inventory_identifies_missing_core_dll(tmp_path, monkeypatch):
    from cutonaut import media

    if media.os.name != "nt":
        pytest.skip("Windows DLL inventory")
    monkeypatch.setattr(media, "cuda_dll_dirs", lambda: [tmp_path])
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    for name in ("cublasLt64_12.dll", "cudnn64_9.dll"):
        (tmp_path / name).touch()
    assert media.cuda_dll_inventory()["missing"] == ["cublas64_12.dll"]
