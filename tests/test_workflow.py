import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import numpy as np

from cutonaut.cli import local_model
from cutonaut.common import CutonautError
from cutonaut.project import Project
from cutonaut.contracts import KINDS, schema_for
from cutonaut.curves import values
from cutonaut.timeline import Segment


ROOT = Path(__file__).resolve().parents[1]


def ff(*args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *map(str, args)],
                          check=True, capture_output=True).stdout


def pixel(path, time, x=160, y=160):
    raw = ff("-ss", time, "-i", path, "-vf", f"format=rgb24,crop=1:1:{x}:{y}",
             "-frames:v", "1", "-f", "rawvideo", "-threads", "1", "-")
    return tuple(raw)


def waveform(path, start, duration):
    return np.frombuffer(ff("-ss", start, "-i", path, "-t", duration, "-map", "0:a", "-ac", "1", "-ar",
                            "48000", "-f", "f32le", "-"), dtype="<f4")


def dominant(signal):
    bins = np.abs(np.fft.rfft(signal * np.hanning(len(signal))))
    return np.argmax(bins) * 48000 / len(signal)


def rate(source, duration, factor=1):
    return {"source_start_ms": source, "segments": [{"mode": "rate", "duration_ms": duration, "rate": factor}]}


class ContractTest(unittest.TestCase):
    def test_schemas_and_exact_ramp(self):
        from jsonschema import Draft202012Validator

        for kind in KINDS:
            schema = schema_for(kind)
            Draft202012Validator.check_schema(schema)
            self.assertIn("Cutonaut Edit Protocol (CEP)", schema["title"])
            self.assertEqual(schema["$id"], f"https://cutonaut.local/schemas/{kind.replace('_', '-')}.schema.json")
        segment = Segment(Fraction(11000), Fraction(1000), Fraction(1), Fraction(3))
        self.assertEqual(segment.at(Fraction(500)), 11750)
        self.assertEqual(segment.end, 13000)
        settings = {"animations": [{"property": "gain_db", "keyframes": [
            {"offset_ms": 0, "value": 0, "interpolation": "step"}, {"offset_ms": 1000, "value": -20}]}]}
        np.testing.assert_array_equal(values(settings, "gain_db", 0, np.array([999., 1000., 1002.5, 1005.])),
                                      [0, 0, -10, -20])

    def test_project_lock_compatibility(self):
        try_lock = """
import os
import sys
with open(sys.argv[1], "a+b") as lock:
    lock.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit(4)
"""
        with tempfile.TemporaryDirectory() as folder:
            project = Project.init(folder)
            lock_paths = [project.root / name for name in (".crabcut.lock", ".cutonaut.lock")]
            with Project.lock_at(project.root):
                for path in lock_paths:
                    self.assertTrue(path.is_file())
                    self.assertEqual(subprocess.run([sys.executable, "-c", try_lock, str(path)]).returncode, 4)
            for path in lock_paths:
                self.assertEqual(subprocess.run([sys.executable, "-c", try_lock, str(path)]).returncode, 0)
                with self.assertRaises(CutonautError) as failure:
                    project.safe_output(path)
                self.assertEqual(failure.exception.code, "PROTECTED_OUTPUT")

    def test_asr_model_environment_compatibility(self):
        with patch.dict(os.environ, {"CRABCUT_ASR_MODEL": "legacy-model"}, clear=True):
            self.assertEqual(local_model(), Path("legacy-model"))
            os.environ["CUTONAUT_ASR_MODEL"] = "current-model"
            self.assertEqual(local_model(), Path("current-model"))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg and ffprobe")
class WorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = tempfile.TemporaryDirectory(prefix="cutonaut-test-")
        base = Path(cls.fixture.name)
        cls.project = base / "Монтаж проекта"
        cls.source = base / "Запись друзей.mp4"
        cls.image = base / "Картинка.png"
        cls.music = base / "Музыка.wav"
        ff("-f", "lavfi", "-i", "color=red:s=320x320:r=20:d=2",
           "-f", "lavfi", "-i", "color=blue:s=320x320:r=20:d=2",
           "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:d=2",
           "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:d=2",
           "-filter_complex", "[0:v][2:a][1:v][3:a]concat=n=2:v=1:a=1[v][a]",
           "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-g", "80", "-c:a", "aac", cls.source)
        ff("-f", "lavfi", "-i", "color=white:s=128x128", "-frames:v", "1", "-threads", "1", cls.image)
        ff("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:d=10", cls.music)
        cls.call("init", "--id", "demo")
        cls.call("import", cls.source, "--id", "source")
        cls.call("import", cls.image, "--id", "picture", "--kind", "image")
        cls.call("import", cls.music, "--id", "music", "--kind", "audio")
        cls.analysis = cls.call("analyze", "--skip-asr")["analysis_id"]

    @classmethod
    def tearDownClass(cls):
        cls.fixture.cleanup()

    @classmethod
    def run_cli(cls, *args, status=0):
        result = subprocess.run([sys.executable, "-m", "cutonaut", "--project", str(cls.project),
                                 "--json", *map(str, args)], cwd=ROOT, capture_output=True,
                                timeout=240, env=os.environ.copy())
        if result.returncode != status:
            raise AssertionError(f"{args}: expected {status}, got {result.returncode}\n"
                                 f"{result.stdout.decode('utf-8')}\n{result.stderr.decode('utf-8')}")
        return result.stdout

    @classmethod
    def call(cls, *args, status=0):
        return json.loads(cls.run_cli("--full", *args, status=status))

    def test_compact_cli_artifacts_and_pagination(self):
        plan = self.store(self.plan("compact_28", timeline=[
            {"clip_id": f"clip_{n:02d}", "source_id": "source", "in_ms": n * 100, "out_ms": (n + 1) * 100}
            for n in range(28)
        ]))
        raw_full = self.run_cli("validate", plan, "--full")
        self.assertFalse((self.project / "plans" / plan.name).exists())
        raw_compact = self.run_cli("validate", plan)
        full, compact = json.loads(raw_full), json.loads(raw_compact)
        self.assertTrue(compact["ok"])
        self.assertEqual(full["duration_ms"], compact["duration_ms"])
        self.assertEqual(compact["timeline_items"], 56)  # Video and audio for each source fragment.
        self.assertEqual(compact["diagnostics"], full["diagnostics"])
        self.assertNotIn("timeline", compact)
        details = Path(compact["validation_file"])
        self.assertEqual(json.loads(details.read_bytes()), {key: value for key, value in full.items() if key != "ok"})
        self.assertEqual(len(raw_compact.splitlines()), 1)
        self.assertLess(len(raw_compact), len(raw_full) // 10)
        self.assertFalse((self.project / "plans" / plan.name).exists())
        print(f"validate (28 fragments): {len(raw_full)} B / {len(raw_full.splitlines())} lines"
              f" -> {len(raw_compact)} B / {len(raw_compact.splitlines())} lines")

        def compact_call(*args, status=0):
            return json.loads(self.run_cli(*args, status=status))

        page = compact_call("inspect", details, "--collection", "timeline", "--fields", "item_id,type",
                            "--offset", 54, "--limit", 3)
        self.assertEqual(page["page"], {"total": 56, "offset": 54, "limit": 3, "next_offset": None})
        self.assertEqual(page["items"], [{key: row[key] for key in ("item_id", "type")}
                                         for row in full["timeline"][54:]])
        first = compact_call("assets", "--fields", "id,kind", "--limit", 1)
        second = compact_call("assets", "--fields", "id,kind", "--limit", 1,
                              "--offset", first["page"]["next_offset"])
        self.assertNotEqual(first["assets"], second["assets"])
        self.assertEqual(first["assets"][0].keys(), {"id", "kind"})
        error = compact_call("assets", "--full", "--limit", 1, status=2)
        self.assertEqual(error["errors"][0]["code"], "CLI_ARGUMENTS")

        compiled_bytes = self.run_cli("compile", plan)
        compiled_full = self.run_cli("compile", plan, "--full")
        print(f"compile: {len(compiled_full)} B / {len(compiled_full.splitlines())} lines"
              f" -> {len(compiled_bytes)} B / {len(compiled_bytes.splitlines())} lines")
        compiled = json.loads(compiled_bytes)
        self.assertEqual(compiled["timeline_items"], compact["timeline_items"])
        self.assertTrue(Path(compiled["compiled_file"]).is_file())
        status = compact_call("status", "--collection", "analyses")
        self.assertIn(status["latest_analysis_id"], status["analyses"])
        self.assertEqual(status["analyses_count"], status["page"]["total"])
        analyzed = compact_call("analyze", "--skip-asr")
        self.assertEqual(analyzed["features"]["transcript"], {"status": "not_run"})
        self.assertTrue(Path(analyzed["manifest_file"]).is_file())
        package = compact_call("export", self.analysis)
        self.assertTrue(Path(package["manifest_file"]).is_file())
        self.assertNotIn("manifest", package)
        caps = compact_call("capabilities", "--fields", "features.transitions")
        self.assertIn("crossfade", caps["features.transitions"])
        preview = compact_call("preview", plan, "--encoder", "cpu", "--end-ms", 250)
        self.assertTrue(Path(preview["output"]).is_file())
        self.assertTrue(Path(preview["report_file"]).is_file())
        self.assertNotIn("timeline", preview["report"])

    def plan(self, plan_id, version="1.0", **rest):
        return {"kind": "edit_plan", "protocol_version": version, "project_id": "demo",
                "analysis_id": self.analysis, "plan_id": plan_id,
                "output": {"width": 320, "height": 320, "fps_num": 20},
                "master_audio": {"normalization": "off", "limiter": False}, **rest}

    def store(self, doc):
        path = self.project / (doc.get("plan_id", doc.get("request_id")) + ".json")
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return path

    @staticmethod
    def curve(name, *points):
        return {"property": name, "keyframes": [
            {"offset_ms": row[0], "value": row[1], **({"interpolation": row[2]} if len(row) == 3 else {})}
            for row in points]}

    @staticmethod
    def solid(name, color, start=0, duration=1000, **options):
        return {"item_id": name, "type": "solid", "color": color, "start_ms": start, "duration_ms": duration, **options}

    def visual_plan(self, name, items, duration=1000, transitions=(), version="1.2"):
        tracks = [{"track_id": f"track_{i}", "items": group,
                   **({"transitions": list(transitions)} if i == 0 and transitions else {})}
                  for i, group in enumerate(items)]
        return self.store(self.plan(name, version, composition={
            "duration_ms": duration, "video_tracks": tracks, "audio_tracks": []}))

    def test_animated_punch_in_pan_and_shake(self):
        video = self.project.parent / "face.mp4"
        ff("-f", "lavfi", "-i", "color=black:s=320x320,drawbox=x=135:y=130:w=50:h=60:color=white:t=fill,"
           "drawbox=x=145:y=146:w=8:h=8:color=black:t=fill,drawbox=x=167:y=146:w=8:h=8:color=black:t=fill",
           "-r", "20", "-t", "1.6", "-c:v", "libx264", "-threads", "1", video)
        self.call("import", video, "--kind", "video", "--id", "face")
        item = {"item_id": "face", "type": "video", "asset_id": "face", "stream_index": 0,
                "retime": rate(0, 1600), "start_ms": 0, "duration_ms": 1600,
                "animations": [
                    self.curve("transform.scale_x", (0, 1, "step"), (200, 1.5), (600, 2, "step"), (800, 1), (850, 1.15), (950, 1.08), (1000, 1)),
                    self.curve("transform.scale_y", (0, 1, "step"), (200, 1.3), (600, 1.6, "step"), (800, 1), (850, 1.12), (950, 1.05), (1000, 1)),
                    self.curve("transform.width_rel", (0, 1, "step"), (1000, .8), (1200, 1)),
                    self.curve("transform.height_rel", (0, 1, "step"), (1000, .7), (1200, 1)),
                    self.curve("transform.x", (0, .5, "step"), (850, .58, "step"), (950, .42, "step"), (1100, .5)),
                    self.curve("transform.y", (0, .5, "step"), (850, .47, "step"), (950, .53, "step"), (1100, .5)),
                    self.curve("transform.rotation_deg", (0, 0, "step"), (850, 5, "step"), (950, -5), (1100, 0)),
                ]}
        out = self.call("render", self.visual_plan("face_zoom", [[item]], 1600), "--encoder", "cpu")["output"]
        self.assertLess(pixel(out, .15, 194, 170)[0], 24)
        self.assertGreater(pixel(out, .2, 194, 170)[0], 225)  # first punched frame
        self.assertLess(pixel(out, .2, 205, 170)[0], 24)
        self.assertGreater(pixel(out, .6, 205, 170)[0], 225)  # smooth ramp enlarged the face
        self.assertGreater(pixel(out, .75, 205, 170)[0], 225)
        self.assertLess(pixel(out, .8, 205, 170)[0], 24)      # exact hard return
        self.assertGreater(pixel(out, .85, 200, 165)[0], 225)
        self.assertGreater(pixel(out, .95, 116, 170)[0], 225)
        self.assertLess(pixel(out, .95, 200, 165)[0], 24)
        self.assertLess(pixel(out, 1, 160, 155)[0], 24)
        self.assertGreater(pixel(out, 1.2, 160, 155)[0], 225)

        # The crop window sweeps across the enlarged face and changes its dimensions.
        item["animations"] = [self.curve("crop.x", (0, .25), (800, .45)),
                              self.curve("crop.y", (0, .20), (800, .33)),
                              self.curve("crop.w", (0, .5), (800, .4)),
                              self.curve("crop.h", (0, .5), (800, .4))]
        item["fit"] = "cover"
        out = self.call("render", self.visual_plan("face_pan", [[item]], 1600, version="1.1"),
                        "--encoder", "cpu")["output"]
        self.assertGreater(pixel(out, 0, 180, 210)[0], 225)
        self.assertLess(pixel(out, .8, 180, 210)[0], 24)
        self.assertGreater(pixel(out, .8, 45, 115)[0], 225)

    def test_animated_effects_and_feathered_mask(self):
        bars = self.project.parent / "animation-bars.png"
        ff("-f", "lavfi", "-i", "color=black:s=320x320,drawbox=w=160:h=160:color=white:t=fill",
           "-frames:v", "1", "-threads", "1", bars)
        self.call("import", bars, "--kind", "image", "--id", "anim_bars")
        image = {"item_id": "bars", "type": "image", "asset_id": "anim_bars", "start_ms": 0,
                 "duration_ms": 1000, "effects": [{"effect_id": "soft", "type": "blur", "params": {"radius_rel": 0}}],
                 "animations": [self.curve("effects.soft.radius_rel", (0, 0), (800, .1))]}
        out = self.call("render", self.visual_plan("blur_ramp", [[image]]), "--encoder", "cpu")["output"]
        samples = [pixel(out, t, 172, 80)[0] for t in (0, .2, .4, .8)]
        self.assertLess(samples[0], 15)
        self.assertTrue(all(a < b for a, b in zip(samples, samples[1:])), samples)

        mask = {"mask_id": "window", "type": "rect", "space": "canvas", "x": .1, "y": .1,
                "w": .3, "h": .35, "feather_rel": .1}
        masked = self.solid("mask", "#FFFFFF", masks=[mask], animations=[
            self.curve("masks.window.x", (0, .1), (800, .55)),
            self.curve("masks.window.y", (0, .1), (800, .25)),
            self.curve("masks.window.w", (0, .3), (800, .2)),
            self.curve("masks.window.h", (0, .35), (800, .5)),
            self.curve("masks.window.feather_rel", (0, .1), (800, .06))])
        out = self.call("render", self.visual_plan("mask_move", [[masked]]), "--encoder", "cpu")["output"]
        self.assertGreater(pixel(out, 0, 64, 80)[0], 225)
        self.assertTrue(80 < pixel(out, 0, 32, 80)[0] < 175)
        self.assertLess(pixel(out, .8, 64, 80)[0], 24)
        self.assertTrue(80 < pixel(out, .8, 176, 120)[0] < 175)
        self.assertGreater(pixel(out, .8, 200, 200)[0], 225)

        image["effects"] = [{"effect_id": "streak", "type": "directional_blur",
                             "params": {"length_rel": .2, "angle_deg": 0},
                             "mask": {**mask, "x": .25, "y": .1, "w": .55, "h": .8}}]
        image["animations"] = [self.curve("effects.streak.angle_deg", (0, 0, "step"), (500, 90))]
        out = self.call("render", self.visual_plan("streak", [[image]]), "--encoder", "cpu")["output"]
        self.assertGreater(pixel(out, 0, 173, 80)[0], 45)
        self.assertLess(pixel(out, 0, 100, 173)[0], 25)
        self.assertLess(pixel(out, .5, 173, 80)[0], 25)
        self.assertGreater(pixel(out, .5, 100, 173)[0], 45)
        self.assertLess(pixel(out, .5, 65, 173)[0], 25)

    def test_spatial_transitions_and_rgb_modes(self):
        for kind in ("wipe", "slide", "push"):
            outgoing = self.solid("out", "#FF0000", duration=1000, masks=[
                {"mask_id": "hole", "type": "rect", "space": "canvas", "invert": True,
                 "x": .52, "y": 0, "w": .12, "h": 1}])
            incoming = self.solid("in", "#00FF00", start=500, duration=1000, masks=[
                {"mask_id": "hole", "type": "rect", "space": "canvas", "invert": True,
                 "x": .65, "y": 0, "w": .15, "h": 1}])
            transition = {"from_item_id": "out", "to_item_id": "in", "duration_ms": 500,
                          "type": kind, "direction": "left_to_right"}
            upper = self.solid("top", "#0000FF", duration=1500,
                               transform={"x": .2, "y": .2, "width_rel": .15, "height_rel": .15})
            out = self.call("render", self.visual_plan(f"transition_{kind}", [[outgoing, incoming], [upper]],
                                                       1500, [transition]), "--encoder", "cpu")["output"]
            self.assertGreater(pixel(out, .5, 40, 160)[0], 220)
            self.assertGreater(pixel(out, .75, 40, 160)[1], 220)
            self.assertGreater(pixel(out, .75, 64, 64)[2], 220)
            self.assertGreater(pixel(out, .75, 250, 160)[0], 220)
            self.assertEqual(pixel(out, .75, 70, 160)[0] > 220, kind == "slide")
            self.assertEqual(pixel(out, .75, 174, 160)[0] > 220, kind == "push")

        base = self.solid("base", "#606060")
        modes = {"multiply": 48, "screen": 175, "add": 224, "overlay": 96}
        items = [self.solid(mode, "#808080", start=i*250, duration=250, blend_mode=mode)
                 for i, mode in enumerate(modes)]
        out = self.call("render", self.visual_plan("rgb_modes", [[base], items]), "--encoder", "cpu")["output"]
        for index, expected in enumerate(modes.values()):
            self.assertLess(abs(pixel(out, index*.25+.1)[0]-expected), 10)
        half = self.solid("half", "#808080", blend_mode="screen", opacity=.5)
        out = self.call("render", self.visual_plan("rgb_half", [[base], [half]]), "--encoder", "cpu")["output"]
        self.assertLess(abs(pixel(out, .1)[0]-136), 10)

    def test_typography_and_counter_decoded(self):
        def text(name, payload, start=0, duration=1000, **options):
            return {"item_id": name, "type": "text", "start_ms": start, "duration_ms": duration,
                    "text": {"size_rel": .12, "outline_rel": 0, **payload}, **options}

        left = {"align": "left"}
        counter = text("counter", {**left, "counter": {"value": -2, "prefix": "N ", "decimals": 1}},
                       animations=[self.curve("text.counter.value", (0, -2), (800, 42))])
        expected = [text(f"value_{i}", {**left, "content": value}, start=1000 + i*200, duration=200)
                    for i, value in enumerate(("N -2.0", "N 20.0", "N 42.0"))]
        out = self.call("render", self.visual_plan("counter_frames", [[counter, *expected]], 1600),
                        "--encoder", "cpu")["output"]

        def frame(path, time):
            raw = ff("-ss", time, "-i", path, "-frames:v", "1", "-pix_fmt", "rgb24", "-threads", "1",
                     "-f", "rawvideo", "-")
            return np.frombuffer(raw, dtype=np.uint8).reshape(320, 320, 3)

        for sample, reference in zip((0, .4, .8), (1, 1.2, 1.4)):
            actual = frame(out, sample)[:, :, 0] > 128
            target = frame(out, reference)[:, :, 0] > 128
            self.assertGreater(np.count_nonzero(actual), 100)
            self.assertLess(np.count_nonzero(actual ^ target), 25)

        words = text("words", {"content": "\u0418\u0306\u042f \u0414\u041e\u041c", "spans": [
            {"start_char": 0, "end_char": 3, "bold": True, "size_scale": 1.2, "color": "#FF0000"}],
            "highlights": [{"start_char": 4, "end_char": 7, "start_ms": 400, "end_ms": 800, "color": "#00FF00"}]},
            animations=[self.curve("text.reveal_fraction", (0, .34, "step"), (200, 1))])
        out = self.call("render", self.visual_plan("styled_words", [[words]]), "--encoder", "cpu")["output"]
        first, highlighted, after = [frame(out, t) for t in (0, .4, .8)]
        self.assertGreater(np.count_nonzero(first[:, :, 0] > 160), 200)
        self.assertLess(np.count_nonzero(first[:, :, 1] > 100), 20)
        early_red = (first[:, :, 0] > 150) & (first[:, :, 1] < 80) & (first[:, :, 2] < 80)
        full_red = (after[:, :, 0] > 150) & (after[:, :, 1] < 80) & (after[:, :, 2] < 80)
        self.assertLess(np.count_nonzero(early_red ^ full_red), 30)
        self.assertGreater(np.count_nonzero((highlighted[:, :, 1] > 140) & (highlighted[:, :, 0] < 75)), 200)
        self.assertGreater(np.count_nonzero((after[:, :, 1] > 140) & (after[:, :, 0] > 140)), 200)

    def test_rejects_animation_target_and_intermediate_crop(self):
        item = self.solid("mask", "#FFFFFF", masks=[
            {"mask_id": "window", "space": "element", "type": "rect", "x": 0, "y": 0, "w": 1, "h": 1}],
            animations=[self.curve("masks.window.x", (0, 0, "ease_out"), (800, .8)),
                        self.curve("masks.window.w", (0, 1, "ease_in"), (800, .2))])
        path = self.visual_plan("invalid_between", [[item]])
        result = self.call("compile", path, status=2)
        self.assertEqual(result["errors"][0]["code"], "INVALID_RECT")
        item["animations"] = [self.curve("effects.missing.radius_rel", (0, 0), (800, .1))]
        result = self.call("compile", self.visual_plan("invalid_target", [[item]]), status=2)
        self.assertEqual(result["errors"][0]["code"], "ANIMATION_TARGET")
        # A combining sequence cannot be split into differently styled runs.
        text = {"item_id": "words", "type": "text", "start_ms": 0, "duration_ms": 1000,
                "text": {"content": "e\u0301", "spans": [{"start_char": 0, "end_char": 1, "bold": True}]}}
        result = self.call("compile", self.visual_plan("invalid_span", [[text]]), status=2)
        self.assertEqual(result["errors"][0]["code"], "TEXT_SPAN")

    def test_cut_speed_loudness_and_revision(self):
        plan = self.plan("basic", timeline=[
            {"clip_id": "b", "source_id": "source", "in_ms": 2250, "out_ms": 3750, "speed": 2},
            {"clip_id": "a", "source_id": "source", "in_ms": 500, "out_ms": 1250, "speed": .5},
        ])
        plan["master_audio"] = {"normalization": "two_pass", "target_lufs": -18, "max_master_gain_db": 12}
        path = self.store(plan)
        compiled = self.call("compile", path)
        self.assertEqual(compiled["nominal_duration_ms"], 2250)
        out = self.call("render", path, "--encoder", "cpu")
        report = out["report"]
        self.assertEqual(report["profile"]["frames"], 45)
        self.assertEqual(report["output_duration_ms"], 2250)
        self.assertGreater(pixel(out["output"], .5)[2], 200)
        self.assertGreater(pixel(out["output"], 1.0)[0], 200)
        self.assertAlmostEqual(dominant(waveform(out["output"], .1, .5)), 660, delta=7)
        self.assertAlmostEqual(dominant(waveform(out["output"], 1.0, .6)), 440, delta=7)
        self.assertAlmostEqual(report["audio_metrics"]["final_lufs"], -18, delta=1)
        self.assertLessEqual(report["audio_metrics"]["final_true_peak_dbtp"], -1.3)
        plan.update(plan_id="basic_rev", parent_plan_id="basic")
        revised = self.call("render", self.store(plan), "--encoder", "cpu")
        self.assertEqual(revised["report"]["cache"]["audio_hits"], 2)
        self.assertGreater(revised["report"]["cache"]["video_hits"], 0)
        self.assertEqual(self.call("analyze", "--skip-asr")["processed_chunks"], 0)

    def test_composition_opacity_j_l_cut_and_cyrillic(self):
        composition = {
            "duration_ms": 7000,
            "video_tracks": [
                {"track_id": "base", "items": [
                    {"item_id": "dark", "type": "solid", "color": "#000000", "start_ms": 0, "duration_ms": 7000},
                ]},
                {"track_id": "meme", "items": [
                    {"item_id": "image", "type": "image", "asset_id": "picture", "start_ms": 3000, "duration_ms": 3000,
                     "transform": {"width_rel": .4}, "animations": [{"property": "opacity", "keyframes":
                         [{"offset_ms": 0, "value": .3}, {"offset_ms": 1000, "value": 1}]}]},
                ]},
                {"track_id": "second", "items": [
                    {"item_id": "red", "type": "video", "source_id": "source", "stream_index": 0, "start_ms": 2000,
                     "duration_ms": 3000, "retime": rate(0, 1000) | {"segments": [
                         {"mode": "rate", "duration_ms": 1000, "rate": 1}, {"mode": "hold", "duration_ms": 2000}]},
                     "transform": {"width_rel": .2, "x": .15, "y": .15}},
                ]},
                {"track_id": "captions", "items": [
                    {"item_id": "words", "type": "text", "start_ms": 2000, "duration_ms": 1000,
                     "transform": {"height_rel": .2, "y": .8}, "text": {"content": "Привет: 100% ' \\ %{pts}"}},
                ]},
            ],
            "audio_tracks": [{"track_id": "voice", "items": [
                {"item_id": "sound", "type": "audio", "source_id": "source", "stream_index": 1,
                 "start_ms": 1500, "duration_ms": 4000, "retime": rate(0, 4000)},
            ]}],
        }
        rendered = self.call("render", self.store(self.plan("layered", "1.1", composition=composition)), "--encoder", "cpu")
        out = rendered["output"]
        self.assertLess(max(pixel(out, 2.95)), 8)
        alpha = pixel(out, 3.0)[0]
        self.assertTrue(59 <= alpha <= 97, alpha)
        self.assertTrue(130 < pixel(out, 3.5)[0] < 210)
        self.assertGreater(pixel(out, 4.0)[0], 240)
        self.assertLess(max(pixel(out, 6.0)), 8)
        self.assertGreater(pixel(out, 4.0, 45, 45)[0], 220)
        self.assertGreater(abs(waveform(out, 1.65, .25)).max(), .03)
        self.assertGreater(abs(waveform(out, 5.2, .2)).max(), .03)
        self.assertLess(abs(waveform(out, 5.8, .2)).max(), .001)
        text_pixels = ff("-ss", 2.4, "-i", out, "-vf", "crop=240:44:40:236", "-frames:v", "1",
                         "-threads", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-")
        self.assertGreater(sum(value > 180 for value in text_pixels), 25)

    def test_music_effects_delivery_and_rejection(self):
        item = {"item_id": "music42", "type": "audio", "asset_id": "music", "stream_index": 0,
                "start_ms": 42000, "duration_ms": 5000, "retime": rate(0, 5000, 2), "pitch_mode": "preserve",
                "audio": {"gain_db": -2}, "effects": [
                    {"effect_id": "filter", "type": "lowpass", "params": {"frequency_hz": 2000}},
                    {"effect_id": "room", "type": "reverb", "params": {"room": .5, "mix": .2, "damping": .5}},
                ]}
        plan = self.plan("music_at_42", "1.2", composition={
            "duration_ms": 48000, "video_tracks": [], "audio_tracks": [{"track_id": "music", "items": [item]}]},
            delivery={"chapters": [{"start_ms": 0, "title": "Начало"}, {"start_ms": 42000, "title": "Музыка"}],
                      "stills": [{"artifact_id": "photo", "timestamp_ms": 42000, "format": "png"}]})
        path = self.store(plan)
        out = self.call("render", path, "--encoder", "cpu")
        self.assertEqual(out["report"]["output_duration_ms"], 48000)
        self.assertLess(abs(waveform(out["output"], 41.3, .5)).max(), .001)
        self.assertAlmostEqual(dominant(waveform(out["output"], 42.6, 1)), 330, delta=4)
        self.assertLess(abs(waveform(out["output"], 47.15, .5)).max(), .001)
        self.assertEqual(len(out["report"]["artifacts"]), 3)
        item["effects"][0]["type"] = "run_shell"
        fail = self.call("validate", self.store(plan), status=2)
        self.assertEqual(fail["errors"][0]["code"], "UNSUPPORTED_OPERATION")
        self.assertIn("suggested_fix", fail["errors"][0])

    def test_publication_error_and_cleanup(self):
        plan = self.store(self.plan("publish_blocked", "1.2", composition={
            "duration_ms": 1000, "video_tracks": [], "audio_tracks": []}))
        dest = self.project / "output" / "blocked.mp4"
        dest.mkdir()
        marker = dest / "keep.txt"
        marker.write_text("existing destination", encoding="utf-8")
        failed = json.loads(self.run_cli("render", plan, "--encoder", "cpu", "--output", dest,
                                         "--overwrite", status=3))
        self.assertEqual(failed["errors"][0]["code"], "OUTPUT_PUBLICATION")
        self.assertIn(dest.name, failed["errors"][0]["message"])
        self.assertEqual(marker.read_text(encoding="utf-8"), "existing destination")
        self.assertFalse(list(dest.parent.glob(".cutonaut-*")))
        report_path, = dest.parent.glob("blocked.*.report.json")
        self.assertEqual(Path(failed["errors"][0]["report_file"]), report_path)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["diagnostics"][-1]["code"], "OUTPUT_PUBLICATION")

    @unittest.skipUnless(os.name == "nt", "requires Windows ACLs")
    def test_windows_publication_inherits_destination_acl(self):
        plan = self.store(self.plan("publish_acl", "1.2", composition={
            "duration_ms": 1000, "video_tracks": [], "audio_tracks": [],
            "audio_buses": [{"bus_id": "music"}]}, delivery={
                "chapters": [{"start_ms": 0, "title": "Start"}],
                "stems": [{"artifact_id": "stem", "bus_ids": ["music"], "format": "wav"}],
                "stills": [{"artifact_id": "still", "timestamp_ms": 0, "format": "png"}]}))
        users = "*S-1-5-32-545"

        def icacls(*args):
            subprocess.run(["icacls", *map(str, args)], check=True, capture_output=True)

        def acl(path):
            dump = self.project / "acl.txt"
            icacls(path, "/save", dump)
            return dump.read_text(encoding="utf-16-le").splitlines()[1]

        for shared, command in [(True, "render"), (False, "preview")]:
            with self.subTest(command=command):
                dest = self.project / "output" / command
                dest.mkdir()
                icacls(dest, "/inheritance:d")
                icacls(dest, "/remove", users)
                if shared:
                    icacls(dest, "/grant", users + ":(OI)(NP)(RX)")
                reference = dest / "reference"
                reference.touch()
                expected = acl(reference)
                self.assertEqual(";;;BU)" in expected or ";;;S-1-5-32-545)" in expected, shared)
                out = self.call(command, plan, "--encoder", "cpu", "--output", dest / "published.mp4")
                for path in [Path(out["report_file"]),
                             *(dest / row["file"] for row in out["report"]["artifacts"])]:
                    self.assertEqual(acl(path), expected, str(path))
                self.assertEqual(pixel(out["output"], .2), (0, 0, 0))
                self.assertFalse(list(dest.glob(".cutonaut-*")))

        base = self.project / "export" / "evidence"
        base.mkdir(exist_ok=True)
        icacls(base, "/grant", users + ":(OI)(CI)(RX)")
        reference = base / "reference"
        reference.mkdir()
        sample = reference / "reference.m4a"
        sample.touch()
        request = {"kind": "evidence_request", "protocol_version": "1.1", "project_id": "demo",
                   "analysis_id": self.analysis, "request_id": "acl_evidence", "items": [
                       {"id": "sample", "type": "audio_excerpt", "source_id": "source", "stream_index": 1,
                        "start_ms": 1000, "end_ms": 1500}]}
        result = self.call("evidence", self.store(request), "--allow-media")
        bundle = Path(result["package"])
        audio = bundle / "sample.m4a"
        self.assertEqual(acl(bundle), acl(reference))
        self.assertEqual(acl(audio), acl(sample))
        self.assertEqual(acl(bundle / "evidence_response.json"), acl(sample))
        self.assertAlmostEqual(dominant(waveform(audio, .1, .2)), 440, delta=5)

    def test_export_and_evidence(self):
        bundle = self.call("export")
        self.assertNotIn(str(self.source), json.dumps(bundle["manifest"]))
        request = {"kind": "evidence_request", "protocol_version": "1.1", "project_id": "demo",
                   "analysis_id": self.analysis, "request_id": "evidence1", "items": [
                       {"id": "m", "type": "audio_metrics", "source_id": "source", "stream_index": 1,
                        "start_ms": 1000, "end_ms": 1500},
                       {"id": "f", "type": "video_excerpt", "source_id": "source", "start_ms": 1000,
                        "end_ms": 1500}]}
        out = json.loads(self.run_cli("evidence", self.store(request)))
        self.assertEqual([row["status"] for row in out["items"]], ["ready", "refused"])
        self.assertTrue(out["items"][1]["warnings"])
        self.assertTrue(Path(out["response_file"]).is_file())
        windows = json.loads((Path(out["package"]) / "m.json").read_text(encoding="utf-8"))
        self.assertEqual([row["start_ms"] for row in windows], [1000, 1250])

    def test_vfr_nonzero_pts_and_delayed_audio(self):
        source = self.project.parent / "PTS source.mkv"
        ff("-f", "lavfi", "-i", "testsrc2=s=320x320:r=20:d=3",
           "-itsoffset", "0.4", "-f", "lavfi", "-i",
           "sine=frequency=880:r=48000:d=2.6",
           "-map", "0:v", "-map", "1:a", "-vf", "select='not(mod(n,3))+eq(mod(n,5),0)'",
           "-fps_mode", "vfr", "-c:v", "libx264", "-c:a", "pcm_s16le", "-output_ts_offset", "5", source)
        media = self.call("import", source, "--id", "vfr")["assets"][0]
        self.assertEqual(media["metadata"]["duration_ms"], 3000)
        self.assertTrue(media["metadata"]["streams"][0]["variable_fps"])
        self.assertEqual(media["metadata"]["streams"][1]["offset_ms"], 400)
        analysis = self.call("analyze", "--source", "vfr", "--skip-asr")["analysis_id"]
        plan = self.plan("pts", timeline=[{"clip_id": "v", "source_id": "vfr", "in_ms": 100, "out_ms": 2500}])
        plan["analysis_id"] = analysis
        out = self.call("render", self.store(plan), "--encoder", "cpu")
        self.assertEqual(out["report"]["output_duration_ms"], 2400)
        self.assertLess(abs(waveform(out["output"], .1, .1)).max(), .001)
        self.assertGreater(abs(waveform(out["output"], .36, .12)).max(), .05)

    def test_adjustment_scope_cube_and_opacity(self):
        lut = self.project.parent / "красный.cube"
        lut.write_text("LUT_3D_SIZE 2\n" + "1 0 0\n" * 8, encoding="utf-8")
        self.call("import", lut, "--id", "red_lut", "--kind", "lut3d")
        composition = {
            "duration_ms": 2000, "audio_tracks": [], "video_tracks": [
                {"track_id": "base", "items": [
                    {"item_id": "blue", "type": "solid", "color": "#0000FF", "start_ms": 0, "duration_ms": 2000}]},
                {"track_id": "grade", "items": [
                    {"item_id": "adj", "type": "adjustment", "start_ms": 0, "duration_ms": 2000,
                     "animations": [{"property": "opacity", "keyframes": [
                         {"offset_ms": 0, "value": 0}, {"offset_ms": 1000, "value": 1}]}],
                     "effects": [{"effect_id": "red_cube", "type": "lut3d",
                                  "params": {"lut_asset_id": "red_lut", "mix": 1}}]}]},
                {"track_id": "stacktop", "items": [
                    {"item_id": "green", "type": "solid", "color": "#00FF00", "start_ms": 0, "duration_ms": 2000,
                     "transform": {"width_rel": .2, "height_rel": .2, "x": .2, "y": .2}}]},
            ],
        }
        out = self.call("render", self.store(self.plan("grade", "1.2", composition=composition)), "--encoder", "cpu")
        self.assertGreater(pixel(out["output"], 0)[2], 210)
        self.assertGreater(pixel(out["output"], 1.5)[0], 210)
        self.assertGreater(pixel(out["output"], 1.5, 65, 65)[1], 210)

    def test_legacy_zoom_fade_and_crossfade(self):
        plan = self.plan("transition", timeline=[
            {"clip_id": "a", "source_id": "source", "in_ms": 0, "out_ms": 1800, "video_effects": [
                {"command_id": "zoom", "type": "zoom", "start_ms": 0, "end_ms": 700,
                 "from_scale": 1, "to_scale": 1.5, "easing": "ease_in_out"},
                {"command_id": "fade", "type": "fade_video", "start_ms": 0, "end_ms": 500,
                 "from_opacity": 0, "to_opacity": 1}]},
            {"clip_id": "b", "source_id": "source", "in_ms": 2000, "out_ms": 3900,
             "transition_in": {"type": "crossfade", "duration_ms": 400}},
        ])
        out = self.call("render", self.store(plan), "--encoder", "cpu")
        self.assertEqual(out["report"]["output_duration_ms"], 3300)
        self.assertLess(max(pixel(out["output"], 0)), 15)
        self.assertGreater(pixel(out["output"], 1.2)[0], 210)
        r, _, b = pixel(out["output"], 1.6)
        self.assertTrue(80 <= r <= 170 and 80 <= b <= 170, (r, b))
        self.assertGreater(pixel(out["output"], 2.0)[2], 210)

    def test_nested_transparency_separate_audio_and_cycle(self):
        red_sting = {
            "sequence_id": "sting", "canvas": {"width": 160, "height": 160, "alpha_mode": "transparent"},
            "composition": {"duration_ms": 500, "video_tracks": [{"track_id": "inner", "items": [
                {"item_id": "badge", "type": "solid", "color": "#FF0000", "start_ms": 0, "duration_ms": 500,
                 "transform": {"width_rel": .4, "height_rel": .4}}]}],
                "audio_tracks": [{"track_id": "inner_sound", "items": [
                    {"item_id": "beep", "type": "tone", "start_ms": 0, "duration_ms": 500,
                     "frequency_hz": 750, "waveform": "sine"}]}]},
        }
        video = [{"item_id": f"video{i}", "type": "sequence_video", "sequence_id": "sting",
                  "start_ms": start, "duration_ms": 500, "retime": rate(0, 500)}
                 for i, start in enumerate((500, 1400))]
        composition = {"duration_ms": 2200, "video_tracks": [
            {"track_id": "blue", "items": [
                {"item_id": "bg", "type": "solid", "color": "#0000FF", "start_ms": 0, "duration_ms": 2200}]},
            {"track_id": "instances", "items": video}],
            "audio_tracks": [{"track_id": "audio", "items": [
                {"item_id": "sound", "type": "sequence_audio", "sequence_id": "sting", "start_ms": 500,
                 "duration_ms": 500, "retime": rate(0, 500)}]}]}
        plan = self.plan("nested", "1.2", sequences=[red_sting], composition=composition)
        out = self.call("render", self.store(plan), "--encoder", "cpu")
        self.assertGreater(pixel(out["output"], .7)[0], 210)
        self.assertGreater(pixel(out["output"], .7, 45, 45)[2], 210)
        self.assertGreater(pixel(out["output"], 1.6)[0], 210)
        self.assertAlmostEqual(dominant(waveform(out["output"], .65, .25)), 750, delta=5)
        self.assertLess(abs(waveform(out["output"], 1.55, .25)).max(), .001)
        mapping = next(row for row in out["report"]["timeline"] if row["item_id"] == "video0")
        self.assertEqual(mapping["instances"][0]["instance_path"], ["video0", "badge"])
        plan["plan_id"] = "cycle"
        red_sting["composition"]["video_tracks"][0]["items"][0] = {
            "item_id": "cycle_child", "type": "sequence_video", "sequence_id": "sting",
            "start_ms": 0, "duration_ms": 500, "retime": rate(0, 500)}
        invalid = self.call("validate", self.store(plan), status=2)
        self.assertEqual(invalid["errors"][0]["code"], "SEQUENCE_CYCLE")

    def test_tail_and_bus_automation(self):
        plan = self.plan("tail", "1.2", composition={
            "duration_ms": 2600, "video_tracks": [],
            "audio_buses": [{"bus_id": "echoes", "gain_db": 0, "animations": [
                {"property": "gain_db", "keyframes": [
                    {"offset_ms": 0, "value": 0, "interpolation": "step"},
                    {"offset_ms": 1500, "value": -40}]}]}],
            "audio_tracks": [{"track_id": "fx", "bus_id": "echoes", "items": [
                {"item_id": "tail_sound", "type": "audio", "source_id": "source", "stream_index": 1,
                 "start_ms": 0, "duration_ms": 2500, "tail_ms": 1500, "retime": rate(0, 1000),
                 "effects": [{"effect_id": "delay", "type": "delay",
                              "params": {"delay_ms": 400, "feedback": .55, "mix": .6}}]}]}]})
        out = self.call("render", self.store(plan), "--encoder", "cpu")
        self.assertGreater(abs(waveform(out["output"], 1.2, .15)).max(), .005)
        self.assertLess(abs(waveform(out["output"], 1.7, .15)).max(), .002)
        self.assertEqual(out["report"]["timeline"][0]["retime"][-1]["type"], "synthetic_silence")

    def test_layer_dissolve_reverse_and_ramp(self):
        red_blue = {"item_id": "reverse", "type": "video", "source_id": "source", "stream_index": 0,
                    "start_ms": 0, "duration_ms": 2000, "retime": rate(4000, 2000, -2)}
        ramp = {"item_id": "ramp", "type": "video", "source_id": "source", "stream_index": 0,
                "start_ms": 1500, "duration_ms": 2000, "retime": {"source_start_ms": 3000, "segments": [
                    {"mode": "ramp", "duration_ms": 2000, "from_rate": -.25, "to_rate": -1.25}]}}
        plan = self.plan("layer_dissolve", "1.1", composition={
            "duration_ms": 3500, "audio_tracks": [], "video_tracks": [{"track_id": "video", "items": [red_blue, ramp],
                "transitions": [{"type": "crossfade", "from_item_id": "reverse", "to_item_id": "ramp",
                                 "duration_ms": 500}]}]})
        out = self.call("render", self.store(plan), "--encoder", "cpu")
        self.assertGreater(pixel(out["output"], .5)[2], 210)
        self.assertGreater(pixel(out["output"], 1.3)[0], 210)
        red, _, blue = pixel(out["output"], 1.75)
        self.assertTrue(80 <= red <= 170 and 80 <= blue <= 170, (red, blue))
        self.assertGreater(pixel(out["output"], 2.2)[2], 210)
        self.assertGreater(pixel(out["output"], 3.2)[0], 210)

    def test_ducking_and_premaster_stem(self):
        composition = {"duration_ms": 3000, "video_tracks": [], "audio_buses": [
            {"bus_id": "speech"},
            {"bus_id": "background", "ducking": {"trigger_bus_id": "speech", "threshold_dbfs": -50,
                                                 "attenuation_db": -12, "attack_ms": 30, "release_ms": 120}}],
            "audio_tracks": [{"track_id": "speech_track", "bus_id": "speech", "items": [
                {"item_id": "trigger", "type": "tone", "start_ms": 1000, "duration_ms": 1000,
                 "frequency_hz": 800, "waveform": "sine"}]},
                {"track_id": "music_track", "bus_id": "background", "items": [
                    {"item_id": "song", "type": "audio", "asset_id": "music", "stream_index": 0,
                     "start_ms": 0, "duration_ms": 3000, "retime": rate(0, 3000)}]}]}
        delivery = {"stems": [{"artifact_id": "music_only", "bus_ids": ["background"], "format": "wav"}]}
        out = self.call("render", self.store(self.plan("duck", "1.2", composition=composition,
                                                       delivery=delivery)), "--encoder", "cpu")
        artifact = out["report"]["artifacts"][1]
        stem = Path(out["output"]).with_name(artifact["file"])
        self.assertEqual(artifact["mix_phase"], "post_bus_pre_master")
        def rms(start):
            return float(np.sqrt(np.mean(waveform(stem, start, .3) ** 2)))
        self.assertGreater(rms(.4), .05)
        self.assertAlmostEqual(rms(1.4) / rms(.4), 10 ** (-12 / 20), delta=.015)
        self.assertAlmostEqual(rms(2.6) / rms(.4), 1, delta=.03)

    def test_static_perspective_mask_and_invalid_quad(self):
        effect = {"effect_id": "warp", "type": "corner_pin", "params": {"corners": [
            {"x": .2, "y": .2}, {"x": .7, "y": .3}, {"x": .8, "y": .7}, {"x": .1, "y": .8}]}}
        plan = self.plan("warp", "1.2", composition={
            "duration_ms": 900, "audio_tracks": [], "video_tracks": [{"track_id": "visual", "items": [
                {"item_id": "overlay", "type": "image", "asset_id": "picture", "start_ms": 0, "duration_ms": 900,
                 "masks": [{"mask_id": "shape", "type": "rect", "space": "element", "x": .15, "y": .15,
                            "w": .7, "h": .7}], "effects": [effect]}]}]})
        out = self.call("render", self.store(plan), "--encoder", "cpu")
        self.assertGreater(pixel(out["output"], .4)[0], 235)
        self.assertLess(max(pixel(out["output"], .4, 25, 25)), 10)
        self.assertLess(max(pixel(out["output"], .4, 70, 72)), 10)
        corners = effect["params"]["corners"]
        corners[1], corners[3] = corners[3], corners[1]
        plan["plan_id"] = "warp_invalid"
        result = self.call("validate", self.store(plan), status=2)
        self.assertEqual(result["errors"][0]["code"], "PERSPECTIVE_GEOMETRY")

    def test_blur_region_gain_mute_and_denoise(self):
        source = self.project.parent / "test-bars-and-noise.mkv"
        ff("-f", "lavfi", "-i", "color=black:s=320x320:r=20:d=2,drawbox=w=160:h=320:color=white:t=fill",
           "-f", "lavfi", "-i", "sine=f=430:r=48000:d=2", "-f", "lavfi", "-i",
           "anoisesrc=a=.007:r=48000:d=2:seed=412",
           "-filter_complex", "[1:a][2:a]amix=inputs=2:normalize=0[a]", "-map", "0:v", "-map", "[a]",
           "-c:v", "libx264", "-c:a", "pcm_s16le", source)
        self.call("import", source, "--id", "noise_fixture")
        analysis = self.call("analyze", "--source", "noise_fixture", "--skip-asr")
        plan = self.plan("effects", timeline=[
            {"clip_id": "original", "source_id": "noise_fixture", "in_ms": 0, "out_ms": 2000},
            {"clip_id": "filtered", "source_id": "noise_fixture", "in_ms": 0, "out_ms": 2000,
             "video_effects": [{"command_id": "soften", "type": "blur_region", "start_ms": 500, "end_ms": 1700,
                                "x": .25, "y": .25, "w": .5, "h": .5, "intensity": 100}],
             "audio_effects": [{"command_id": "noise", "type": "denoise", "start_ms": 0, "end_ms": 2000,
                                "strength": 1, "mode": "light"},
                               {"command_id": "attenuate", "type": "gain", "start_ms": 950, "end_ms": 1500, "db": -6},
                               {"command_id": "quiet", "type": "mute", "start_ms": 1500, "end_ms": 1950}]},
        ])
        plan["analysis_id"] = analysis["analysis_id"]
        out = self.call("render", self.store(plan), "--encoder", "cpu")["output"]
        self.assertGreater(pixel(out, .8, 154, 160)[0], 235)
        self.assertLess(pixel(out, 2.8, 154, 160)[0], 228)
        self.assertGreater(pixel(out, 2.8, 154, 40)[0], 235)
        baseline = waveform(out, .5, .3)
        cleaned = waveform(out, 2.5, .3)
        lowered = waveform(out, 3.1, .3)
        def band_energy(signal):
            spectrum = np.fft.rfft(signal * np.hanning(len(signal)))
            return np.linalg.norm(spectrum[1500:])
        self.assertLess(band_energy(cleaned), .8 * band_energy(baseline))
        self.assertAlmostEqual(np.linalg.norm(lowered) / np.linalg.norm(cleaned), .50, delta=.06)
        self.assertLess(np.abs(waveform(out, 3.65, .2)).max(), .002)

    @unittest.skipUnless(os.environ.get("CUTONAUT_TEST_SPEECH") and os.environ.get("CUTONAUT_ASR_MODEL"),
                         "requires a local speech fixture and Faster Whisper weights")
    def test_real_asr_segments_words_and_cached_retry(self):
        speech = Path(os.environ["CUTONAUT_TEST_SPEECH"])
        self.call("import", speech, "--id", "speech_fixture")
        mode = os.environ.get("CUTONAUT_TEST_ASR_DEVICE", "cpu")
        doc = self.call("analyze", "--source", "speech_fixture", "--require-asr", "--device", mode, "--language", "en")
        self.assertEqual(doc["features"]["transcript"]["status"], "ready")
        self.assertIn(mode, doc["features"]["transcript"]["devices"])
        bundle = self.call("export", doc["analysis_id"])
        duration = bundle["manifest"]["sources"][0]["duration_ms"]
        request = {"kind": "evidence_request", "protocol_version": "1.1", "project_id": "demo",
                   "analysis_id": doc["analysis_id"], "request_id": "asr", "items": [
                       {"id": "words", "type": "word_transcript", "source_id": "speech_fixture", "stream_index": 0,
                        "start_ms": 0, "end_ms": duration}]}
        result = self.call("evidence", self.store(request))
        json_path = Path(result["package"]) / "words.json"
        rows = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertGreater(sum(len(row["words"]) for row in rows), 5)
        for row in rows:
            self.assertTrue(0 <= row["start_ms"] < row["end_ms"] <= duration)
            for word in row["words"]:
                self.assertTrue(0 <= word["start_ms"] <= word["end_ms"] <= duration)
        cache_root = self.project / "cache" / "analysis" / "asr"
        def checkpoint_mtimes():
            return {path: path.stat().st_mtime_ns for path in cache_root.rglob("*.json")}
        before = checkpoint_mtimes()
        clip = {"item_id": "speech", "type": "audio", "source_id": "speech_fixture",
                "stream_index": 0, "start_ms": 0, "duration_ms": 2000, "retime": rate(0, 2000)}
        first = self.plan("asr_cut", "1.1", composition={"duration_ms": 2000, "video_tracks": [],
                          "audio_tracks": [{"track_id": "voice", "items": [clip]}]})
        first["analysis_id"] = doc["analysis_id"]
        self.call("render", self.store(first), "--encoder", "cpu")
        first.update(plan_id="asr_revision", parent_plan_id="asr_cut")
        clip["audio"] = {"gain_db": -3}
        self.call("render", self.store(first), "--encoder", "cpu")
        self.assertTrue(before)
        self.assertEqual(before, checkpoint_mtimes())
        retry = self.call("analyze", "--source", "speech_fixture", "--require-asr", "--device", mode, "--language", "en")
        self.assertEqual(retry["analysis_id"], doc["analysis_id"])
        self.assertEqual(retry["processed_chunks"], 0)


if __name__ == "__main__":
    unittest.main()


def test_agent_resources_without_project(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}

    def cli(*args):
        return subprocess.run([sys.executable, "-m", "cutonaut", *args], cwd=tmp_path,
                              env=env, encoding="utf-8", capture_output=True, stdin=subprocess.DEVNULL)

    guide = cli("guide")
    assert guide.returncode == 0
    assert "cutonaut schema edit-plan" in guide.stdout
    assert json.loads(cli("guide", "--json").stdout)["guide"] == guide.stdout
    assert set(json.loads(cli("schema").stdout)["schemas"]) == {kind.replace("_", "-") for kind in KINDS}
    for kind in KINDS:
        assert json.loads(cli("schema", kind).stdout) == schema_for(kind)
    from cutonaut.contracts import validate_doc

    for name in json.loads(cli("examples").stdout)["examples"]:
        example = json.loads(cli("examples", name).stdout)
        validate_doc(example, example["kind"])
    error = cli("schema", "../project", "--json")
    assert error.returncode == 2
    diagnostic, = json.loads(error.stdout)["errors"]
    assert diagnostic["code"] == "CLI_ARGUMENTS"
    assert diagnostic["suggested_fix"]
    assert not list(tmp_path.iterdir())
