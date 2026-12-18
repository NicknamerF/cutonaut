import json
from pathlib import Path
import shutil

import pytest

from cutonaut.benchmark import compare_reports, synthetic_fixture
from cutonaut.cli import main
from cutonaut.common import CutonautError, file_hash, read_json, write_json


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
def test_synthetic_benchmark_oracles_and_comparison(tmp_path, capsys):
    target = tmp_path / "run"
    assert main(["benchmark", "run", str(target), "--json"]) == 0
    reply = json.loads(capsys.readouterr().out)
    report_file = Path(reply["report_file"])
    report = read_json(report_file)
    trial, = report["trials"]
    rows = trial["stages"]
    assert reply["correctness_passed"] and trial["correctness"]["passed"]
    assert rows["analysis_cold"]["processed_chunks"] > 0
    assert rows["analysis_warm"]["processed_chunks"] == 0
    assert rows["analysis_warm"]["cached_chunks"] > 0
    assert rows["evidence_exact_cold"]["artifacts"]["bytes"] > rows["evidence_local_cold"]["artifacts"]["bytes"]
    assert rows["evidence_exact_warm"]["cache"]["frames"]["hits"] > 0
    assert rows["render_first"]["encoder"] == "libx264"
    assert report["setup"]["capabilities_compact"]["stdout_bytes"] < report["setup"]["capabilities_full"]["stdout_bytes"]
    assert trial["correctness"]["output_grid"]["decoded_audio_samples"] == 144000

    other = tmp_path / "synthetic-copy.mkv"
    synthetic_fixture(other)
    assert file_hash(other) == report["settings"]["fixture_sha256"]
    assert main(["benchmark", "compare", str(report_file), str(report_file), "--json"]) == 0
    comparison = json.loads(capsys.readouterr().out)
    assert comparison["stages"]["analysis_cold"]["wall_speedup"] == 1
    mismatched = tmp_path / "mismatch.json"
    report["settings"]["field_start_ms"] = 100
    write_json(mismatched, report)
    with pytest.raises(CutonautError, match="identical fixture"):
        compare_reports(report_file, mismatched)
