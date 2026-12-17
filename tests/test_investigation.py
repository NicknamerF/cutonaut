import json
import subprocess
import sys
from pathlib import Path

from cutonaut.media import ffmpeg
from cutonaut.project import Project


def cli(project, *args):
    result = subprocess.run([sys.executable, "-m", "cutonaut", "--project", str(project.root),
                             "--json", *map(str, args)], check=True, capture_output=True, encoding="utf-8")
    return json.loads(result.stdout)


def multistream(tmp_path):
    source = tmp_path / "multistream.mkv"
    ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=10",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
            "-f", "lavfi", "-i", "sine=f=440:r=16000",
            "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "2:a",
            "-t", "10", "-c:v", "libx264", "-c:a", "pcm_s16le", source])
    project = Project.init(tmp_path / "project")
    project.register(source, media_id="test")
    return project


def test_survey_all_streams_including_unselected_tracks(tmp_path):
    project = multistream(tmp_path)
    output = cli(project, "survey-audio", "test")
    report = json.loads(Path(output["survey_file"]).read_text(encoding="utf-8"))
    silent, tone, duplicate = report["tracks"]
    assert silent["stream_index"] == 1
    assert silent["samples"][0]["silence_fraction"] == 1
    assert silent["samples"][0]["rms_dbfs"] is None
    assert tone["samples"][0]["sample_peak_dbfs"] > -20
    assert tone["possible_duplicates"] == [duplicate["stream_index"]]
    assert len(tone["samples"]) == 5 and tone["samples"][-1]["end_ms"] == 10000
    assert report["recommendations"]["asr_review_order"] == [2, 3, 1]
    assert report["recommendations"]["mix_audition"] == [1, 2, 3]
    assert tone["speech_indication"] == "not_assessed"

