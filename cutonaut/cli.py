import argparse
import importlib.util
from importlib.resources import files
import json
import os
import sys
import sysconfig
from shutil import which
from pathlib import Path

from . import __version__
from .analysis_cache import CACHE_GROUPS, cache_inventory
from .asr_environment import MODEL_REPOS, cached_models, local_model, missing_model_files, model_cache, prepare_model
from .catalog import GROUPS, catalog
from .common import CutonautError, atomic_text, digest, notice, publication, read_json, write_json
from .cli_output import check_result_options, collection_options, compact_result, field_option
from .contracts import KINDS, VERSIONS, capabilities, schema_for
from .editing_guide import LANGUAGES, TOPICS, editing_guide
from .media import MEDIA_SUFFIXES, cuda_dll_inventory, hardware, probe, summarize
from .project import Project


EXAMPLES = {
    "edit-plan": "edit_plan.json",
    "sequence-mix": "sequence_mix.json",
    "sound-bridge": "sound_bridge.json",
    "keyframes": "keyframes.json",
    "evidence-request": "evidence_request.json",
    "local-evidence-request": "local_evidence_request.json",
    "event-card": "event_card.json",
}


class Parser(argparse.ArgumentParser):
    machine_mode = False

    def error(self, message):
        raise CutonautError("CLI_ARGUMENTS", message)

    def print_help(self, file=None):
        if self.machine_mode:
            print(json.dumps({"ok": True, "help": self.format_help()}, ensure_ascii=False), file=file)
        else:
            super().print_help(file)


class VersionAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        print(json.dumps({"ok": True, "engine_version": __version__}) if parser.machine_mode else __version__)
        parser.exit()


def millis(value):
    if not value.isascii() or not value.isdecimal() or len(value) > 10:
        raise argparse.ArgumentTypeError("expected nonnegative integer milliseconds")
    return int(value)


def parser(machine_mode=False):
    root = Parser(prog="cutonaut", description="Local JSON-driven media analysis and editing. All commands are noninteractive.")
    root.machine_mode = machine_mode
    root.add_argument("--version", action=VersionAction, nargs=0, help="show the engine version")
    root.add_argument("--project", "-p", type=Path, help="project root; defaults to the closest parent project")
    root.add_argument("--json", action="store_true", help="machine-readable result or error on stdout")
    root.add_argument("--profile", action="store_true", help="include pipeline timings, backend and memory")
    root.add_argument("--full", action="store_true", help="return the original detailed result")
    commands = root.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, summary):
        sub = commands.add_parser(name, help=summary, description=summary)
        sub.machine_mode = machine_mode
        return sub

    guide = command("guide", "Read the installed workflow or retrieve an editing topic.")
    guide.add_argument("section", nargs="?", choices=("topics",))
    guide.add_argument("topic", nargs="?", choices=tuple(TOPICS))
    guide.add_argument("--language", choices=LANGUAGES, default="en")
    skill = command("skill", "Print the packaged skill or install it in an explicit skills directory.")
    skill.add_argument("--install", type=Path, metavar="SKILLS_DIR",
                       help="write or update SKILLS_DIR/cutonaut/SKILL.md")
    reference = command("catalog", "List installed CEP editing topics or inspect one operation.")
    reference.add_argument("topic", nargs="?", choices=tuple(GROUPS))
    reference.add_argument("operation", nargs="?")
    reference.add_argument("--protocol", choices=VERSIONS, default=VERSIONS[-1])
    reference.add_argument("--schema", action="store_true", help="include the operation JSON Schema fragment")
    reference.add_argument("--example", action="store_true", help="include a minimal insertion example")
    reference.add_argument("--check", action="store_true", help="check for required local FFmpeg filters")
    schema = command("schema", "Print a packaged JSON Schema or list available document kinds.")
    schema.add_argument("kind", nargs="?", choices=[kind.replace("_", "-") for kind in KINDS],
                        type=lambda value: value.replace("_", "-"))
    examples = command("examples", "Print a packaged CEP example or list available examples.")
    examples.add_argument("example", nargs="?", choices=EXAMPLES)
    doctor = command("doctor", "Probe FFmpeg, encoders, GPU, and ASR dependencies.")
    doctor.add_argument("--test-asr", action="store_true", help="run short inference using local weights")
    doctor.add_argument("--model", type=Path, help="override the detected local model for --test-asr")
    doctor.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    doctor.add_argument("--allow-cpu-fallback", action="store_true", help="allow CPU if the auto ASR probe fails")
    prepare = command("prepare-asr", "Locate or explicitly download a Faster Whisper model into the local cache.")
    prepare.add_argument("model_name", choices=MODEL_REPOS)
    prepare.add_argument("--allow-download", action="store_true", help="authorize downloading model weights")
    from .tts import DEFAULT_VOICE, PARAMETERS, VOICES

    tts = command("tts", "Prepare local voices and register synthesized speech as WAV.")
    tts_actions = tts.add_subparsers(dest="action", required=True)
    tts_actions.add_parser("voices", help="list curated voices and local preparation status")
    tts_probe = tts_actions.add_parser("doctor", help="diagnose voice and Piper availability")
    tts_probe.add_argument("--voice", choices=tuple(VOICES), default=DEFAULT_VOICE)
    tts_probe.add_argument("--test", action="store_true", help="run a short local inference probe")
    tts_prepare = tts_actions.add_parser("prepare", help="verify or explicitly download a curated voice")
    tts_prepare.add_argument("voice", choices=tuple(VOICES))
    tts_prepare.add_argument("--allow-download", action="store_true")
    tts_synth = tts_actions.add_parser("synth", help="register one local generated speech WAV")
    tts_synth.add_argument("--voice", choices=tuple(VOICES), required=True)
    tts_synth.add_argument("--language", required=True, help="voice language code, e.g. ru")
    text = tts_synth.add_mutually_exclusive_group(required=True)
    text.add_argument("--text")
    text.add_argument("--text-file", type=Path, help="UTF-8 narration file")
    for key in PARAMETERS:
        tts_synth.add_argument("--" + key.replace("_", "-"), type=float)
    bench = command("benchmark", "Measure a reproducible local agent workflow and compare reports.")
    bench_actions = bench.add_subparsers(dest="action", required=True)
    bench_run = bench_actions.add_parser("run", help="run in a new directory with independent per-trial projects")
    bench_run.add_argument("directory", type=Path)
    bench_run.add_argument("--trials", type=int, default=1)
    bench_run.add_argument("--encoder", choices=("cpu", "nvenc"), default="cpu")
    bench_run.add_argument("--engine-python", type=Path, help="Python in an alternate installed Cutonaut environment")
    bench_run.add_argument("--label", help="optional revision label to record in the report")
    bench_run.add_argument("--source", type=Path, help="use a private local field video with audio")
    bench_run.add_argument("--field-start-ms", type=millis, default=0)
    bench_run.add_argument("--model", type=Path, help="prepared local Faster Whisper model for optional ASR timing")
    bench_run.add_argument("--speech", type=Path, help="local synthetic speech fixture for optional ASR timing")
    bench_run.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    bench_run.add_argument("--language", help="optional ASR language")
    bench_compare = bench_actions.add_parser("compare", help="compare two benchmark reports under matched conditions")
    bench_compare.add_argument("baseline", type=Path)
    bench_compare.add_argument("candidate", type=Path)
    bench_compare.add_argument("--backends", action="store_true", help="allow encoder or ASR device differences")
    init = command("init", "Create a project and optionally import source files in one operation.")
    init.add_argument("directory", nargs="?", type=Path, help="default: current directory")
    init.add_argument("--id", dest="project_id", help="optional stable project ID")
    init.add_argument("--media", type=Path, action="append", default=[], help="source to register; repeatable")
    add = command("import", "Register local media by SHA-256 without copying or modifying it.")
    add.add_argument("media", nargs="+", type=Path, help="local paths")
    add.add_argument("--kind", choices=("source", "video", "audio", "image", "lut3d"), default="source")
    add.add_argument("--id", dest="media_id", help="stable ID for a single file")
    add.add_argument("--label", help="label for external packages; defaults to ID")
    add.add_argument("--stream", type=int, action="append", help="audio stream index to select; repeatable")
    collection_options(command("assets", "List registered resources and technical metadata."))
    task = command("analyze", "Resume local audio/scene analysis and optional Faster Whisper transcription.")
    task.add_argument("--source", action="append", help="analyze only these registered IDs; repeatable")
    task.add_argument("--stream", type=int, action="append",
                      help="override selected audio stream(s) for one source; repeatable")
    task.add_argument("--input", type=Path, action="append", default=[], help="automatically register source; repeatable")
    task.add_argument("--model", type=Path, help="local CTranslate2 Faster Whisper model directory")
    task.add_argument("--allow-cpu-fallback", action="store_true", help="allow CPU if the auto ASR preflight fails")
    task.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    task.add_argument("--language", help="language code, e.g. ru; autodetection by default")
    task.add_argument("--prompt", help="local vocabulary hint passed to ASR")
    task.add_argument("--refresh", choices=("visual", "audio", "asr"), action="append", default=[])
    task.add_argument("--visual-review", action="store_true", help="measure source luma activity during global analysis")
    task.add_argument("--skip-asr", action="store_true", help="measure audio and scenes without ASR")
    task.add_argument("--require-asr", action="store_true", help="fail if a local ASR engine and model cannot be used")
    survey = command("survey-audio", "Sample every audio stream of a registered source.")
    survey.add_argument("source_id")
    survey.add_argument("--model", type=Path)
    survey.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    survey.add_argument("--language")
    survey.add_argument("--allow-cpu-fallback", action="store_true")
    export = command("export", "Write a path-free editor package with manifest, review parts and current schema.")
    export.add_argument("analysis_id", nargs="?", help="defaults to most recently saved analysis")
    export.add_argument("--protocol", choices=VERSIONS, default="1.1")
    export.add_argument("--allow-media", action="store_true", help="include sparse local overview frames")
    request = command("evidence", "Answer a bounded evidence request using local project data.")
    request.add_argument("request", type=Path)
    request.add_argument("--plan", type=Path, help="edit plan for OUTPUT evidence")
    cuts = command("review-cuts", "Batch technical warnings around compiled source joins.")
    cuts.add_argument("plan", type=Path)
    cuts.add_argument("--offset", dest="cut_offset", type=int, default=0)
    cuts.add_argument("--count", type=int, default=10)
    cuts.add_argument("--radius-ms", type=millis, default=1250)
    cuts.add_argument("--card", action="append", default=[])
    cuts.add_argument("--allow-media", action="store_true")
    request.add_argument("--refresh", choices=("frames", "local", "asr", "audio", "visual"), action="append", default=[])
    request.add_argument("--model", type=Path, help="local Faster Whisper weights for local transcript items")
    request.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    request.add_argument("--language")
    request.add_argument("--prompt", help="local vocabulary hint passed to Faster Whisper")
    request.add_argument("--allow-cpu-fallback", action="store_true")
    cards = command("event-card", "Save and read optional project-local event cards.")
    card_actions = cards.add_subparsers(dest="action", required=True)
    save = card_actions.add_parser("save", help="create a card or replace its current revision")
    save.add_argument("document", type=Path)
    get = card_actions.add_parser("get", help="retrieve a card by ID")
    get.add_argument("card_id")
    field_option(get)
    listing = card_actions.add_parser("list", help="page through cards in SOURCE order")
    listing.add_argument("--source", help="limit results to a registered source ID")
    listing.add_argument("--start-ms", type=millis)
    listing.add_argument("--end-ms", type=millis)
    collection_options(listing)
    for action in (save, get, listing):
        action.machine_mode = machine_mode
    cache = command("cache", "Inspect or prune project analytics and validation checkpoints.")
    cache.add_argument("action", choices=("info", "prune"))
    cache.add_argument("--group", choices=tuple(CACHE_GROUPS))
    cache.add_argument("--max-bytes", type=int, help="byte budget for prune (zero clears selected groups)")
    request.add_argument("--allow-media", action="store_true", help="permit local thumbnails and media excerpts")
    field_option(command("capabilities", "Return the supported operations and hardware profile."))
    for name in ("validate", "compile", "preview", "render"):
        descriptions = {"validate": "Validate structure, identity, media, ranges and operation support.",
                        "compile": "Save a plan revision and compile frame/sample and source mapping.",
                        "preview": "Render a lower-resolution preview using the shared timeline.",
                        "render": "Encode, measure, validate and publish a final MP4 and JSON report."}
        sub = command(name, descriptions[name])
        sub.add_argument("plan", nargs="?", type=Path, help="plan JSON; defaults to edit_plan.json in current directory")
        if name in {"preview", "render"}:
            sub.add_argument("--output", "-o", type=Path, help="local MP4 path")
            sub.add_argument("--encoder", choices=("auto", "cpu", "nvenc"), default="auto")
            sub.add_argument("--no-cpu-fallback", action="store_true", help="require NVENC when encoding in auto mode")
            sub.add_argument("--overwrite", action="store_true", help="replace existing derived outputs")
        if name == "preview":
            sub.add_argument("--start-ms", type=millis)
            sub.add_argument("--end-ms", type=millis)
    preflight = command("audio-preflight", "Measure a draft mix, source fragments and AAC mastering before video.")
    preflight.add_argument("plan", type=Path)
    preflight.add_argument("--start-ms", type=millis, default=0)
    preflight.add_argument("--end-ms", type=millis)
    preflight.add_argument("--bus", action="append", default=[])
    preflight.add_argument("--voice-target-lufs", type=float)
    preflight.add_argument("--allow-media", action="store_true")
    batch = command("preview-batch", "Compare two or more short CEP plan variants.")
    batch.add_argument("plans", nargs="+", type=Path)
    batch.add_argument("--start-ms", type=millis, default=0)
    batch.add_argument("--end-ms", type=millis)
    batch.add_argument("--audio-only", action="store_true")
    batch.add_argument("--encoder", choices=("cpu", "nvenc"), default="cpu")
    inspect = command("inspect", "Read a local JSON artifact, registered resource, or media probe.")
    inspect.add_argument("target", help="resource ID or existing media/JSON file")
    collection_options(inspect)
    inspect.add_argument("--collection", help="dot-separated path to an array, or . for the root array")
    status = command("status", "Report registered media, analysis IDs and saved plan revisions.")
    collection_options(status, fields=False)
    status.add_argument("--collection", choices=("analyses", "plans", "reports"))
    return root


def find_project(explicit):
    if explicit:
        return explicit
    current = Path.cwd()
    return next((path for path in (current, *current.parents) if (path / "project.json").is_file()), current)


def import_new(project, paths):
    ids = []
    for path in paths:
        target = path.resolve()
        existing = next((entry["id"] for entry in project.media.values()
                         if entry["kind"] == "source" and Path(entry["path"]) == target), None)
        ids.append(existing or project.register(target)["id"])
    return ids


def latest_analysis(project):
    files = list((project.root / "cache" / "analysis" / "manifests").glob("*.json"))
    if not files:
        raise CutonautError("UNKNOWN_ANALYSIS", "No analysis yet. Run cutonaut analyze first.")
    return max(files, key=lambda path: path.stat().st_mtime_ns).stem


def maintain_render_cache(project):
    limit = 16 * 1024**3
    files = [file for folder, pattern in (("video", "*.mp4"), ("audio", "*.f32"))
             for file in (project.root / "cache" / folder).glob(pattern)
             if len(file.stem) == 64 and all(char in "0123456789abcdef" for char in file.stem) and not file.is_symlink()]
    entries = [(file.stat(), file) for file in files]
    total = sum(stat.st_size for stat, _ in entries)
    for stat, file in sorted(entries, key=lambda entry: entry[0].st_mtime_ns):
        if total <= limit:
            break
        file.unlink(missing_ok=True)
        total -= stat.st_size


def execute(args):
    name = args.command
    if name == "guide":
        if args.section == "topics":
            return editing_guide(args.topic, args.language)
        return {"guide": files("cutonaut").joinpath("AGENT_GUIDE.md").read_text(encoding="utf-8")}
    if name == "skill":
        skill = files("cutonaut").joinpath("SKILL.md").read_text(encoding="utf-8")
        if args.install is None:
            return {"skill": skill}
        target = args.install / "cutonaut" / "SKILL.md"
        atomic_text(target, skill)
        return {"skill_file": str(target.resolve()), "engine_version": __version__}
    if name == "catalog":
        if not args.operation and (args.schema or args.example or args.check):
            raise CutonautError("CLI_ARGUMENTS", "--schema, --example and --check require a topic and operation")
        return catalog(args.protocol, args.topic, args.operation, include_schema=args.schema,
                       include_example=args.example, filters=hardware()["filters"] if args.check else None)
    if name == "schema":
        if args.kind is None:
            return {"schemas": [kind.replace("_", "-") for kind in KINDS]}
        return schema_for(args.kind)
    if name == "examples":
        if args.example is None:
            return {"examples": list(EXAMPLES)}
        template = files("cutonaut").joinpath("examples", EXAMPLES[args.example])
        return json.loads(template.read_text(encoding="utf-8"))
    if name == "benchmark":
        from .benchmark import benchmark, compare_reports

        if args.action == "compare":
            return compare_reports(args.baseline, args.candidate, backend_comparison=args.backends)
        return benchmark(args.directory, engine_python=args.engine_python, label=args.label, repeats=args.trials,
                         encoder=args.encoder, source=args.source, field_start=args.field_start_ms,
                         model=args.model, device=args.device, language=args.language, speech=args.speech)
    if name == "tts":
        from .tts import PARAMETERS, list_voices, prepare_voice, read_text, synthesize, tts_doctor

        if args.action == "voices":
            return list_voices()
        if args.action == "doctor":
            return tts_doctor(args.voice, args.test)
        if args.action == "prepare":
            target = prepare_voice(args.voice, args.allow_download)
            return {"voice": args.voice, "directory": str(target), "status": "prepared"}
        text = read_text(args.text_file) if args.text_file is not None else args.text
        settings = {key: getattr(args, key) for key in PARAMETERS if getattr(args, key) is not None}
        return synthesize(Project(find_project(args.project)), text, args.voice, args.language, **settings)
    if name == "prepare-asr":
        path = prepare_model(args.model_name, args.allow_download)
        return {"model": str(path), "model_name": args.model_name}
    if name == "doctor":
        machine = dict(hardware())
        filters = machine.pop("filters")
        machine["installation"] = {
            "python": sys.executable,
            "package": str(Path(__file__).resolve().parent),
            "launcher_on_path": which("cutonaut"),
            "scripts": sysconfig.get_path("scripts"),
            "user_scripts": sysconfig.get_path("scripts", scheme=sysconfig.get_preferred_scheme("user")),
        }
        machine["editing_filters"] = {key: key in filters for key in
                                      ("drawtext", "loudnorm", "atempo", "rubberband", "lut3d", "exposure")}
        model = args.model or local_model()
        missing = missing_model_files(model) if model else None
        machine["asr"] = {
            "status": ("dependencies_missing" if not machine["asr_installed"] else
                       "model_missing" if model is None or missing else "untested"),
            "model": str(model.resolve()) if model else None,
            "model_missing_files": missing,
            "cache": str(model_cache()),
            "cached_models": {name: str(path) for name, path in cached_models(model_cache()).items()},
            "cuda_libraries": cuda_dll_inventory(),
        }
        if args.test_asr:
            if not model:
                raise CutonautError("ASR_MODEL_REQUIRED", "Use --model to select local Faster Whisper weights", exit_code=3)
            from .analysis import verify_asr
            machine["asr_probe"] = verify_asr(model, args.device, args.allow_cpu_fallback)
            machine["asr"]["status"] = "ready"
        return {**machine, "local_asr_model": model is not None and not missing, "engine_version": __version__}
    if name == "init":
        project = Project.init(args.directory or args.project or Path.cwd(), args.project_id)
        with project.lock_at(project.root):
            ids = import_new(project, args.media)
        return {"project": str(project.root), "project_id": project.id, "sources": ids}
    directory = find_project(args.project)
    if name == "capabilities" and not (directory / "project.json").is_file():
        return capabilities(hardware())
    if name == "analyze" and args.input and not (directory / "project.json").exists():
        Project.init(directory)
    project = Project(directory)
    if name == "event-card":
        from .event_cards import get_card, list_cards, save_card

        if args.action == "save":
            return save_card(project, read_json(args.document))
        with project.lock_at(project.root):
            project.reload()
            if args.action == "get":
                return get_card(project, args.card_id)
            return {"items": list_cards(project, source=args.source, start=args.start_ms, end=args.end_ms)}
    with project.lock_at(project.root):
        project.reload()
        if name == "import":
            if len(args.media) > 1 and (args.media_id or args.label):
                raise CutonautError("CLI_ARGUMENTS", "--id and --label require exactly one media path")
            return {"assets": [project.register(path, args.kind, args.media_id, args.label, args.stream)
                               for path in args.media]}
        if name == "assets":
            return {"assets": [project.public(entry) for entry in project.media.values()]}
        if name == "capabilities":
            return capabilities(hardware(), project)
        if name == "status":
            manifests = list((project.root / "cache" / "analysis" / "manifests").glob("*.json"))
            latest = (max(manifests, key=lambda path: path.stat().st_mtime_ns).stem
                      if manifests and not args.full else None)
            return {"project_id": project.id, "assets": len(project.media),
                    **({"latest_analysis_id": latest} if not args.full else {}),
                    "analyses": sorted(path.stem for path in manifests),
                    "plans": sorted(path.stem for path in (project.root / "plans").glob("*.json")),
                    "reports": sorted(path.name for path in (project.root / "output").glob("*.report.json"))}
        if name == "inspect":
            if args.target in project.media:
                return project.public(project.resource(args.target, ("source", "audio", "video", "image", "lut3d")))
            path = Path(args.target).resolve(strict=True)
            if path.suffix.lower() == ".json":
                return read_json(path, 64 * 1024**2)
            return summarize(probe(path))
        if name == "cache":
            if ((args.action == "prune") != (args.max_bytes is not None) or
                    (args.max_bytes is not None and args.max_bytes < 0)):
                raise CutonautError("CLI_ARGUMENTS", "Cache prune requires nonnegative --max-bytes")
            return cache_inventory(project, args.group, args.max_bytes)
        if name == "survey-audio":
            from .survey import survey_audio
            return survey_audio(project, args.source_id, model=args.model, device=args.device,
                                language=args.language, allow_cpu_fallback=args.allow_cpu_fallback)
        if name == "analyze":
            from .analysis import analyze
            paths = args.input
            if not paths and not any(row["kind"] == "source" for row in project.media.values()):
                paths = sorted(path for path in (project.root / "media").glob("*")
                               if path.is_file() and path.suffix.lower() in MEDIA_SUFFIXES)
            ids = import_new(project, paths)
            if args.require_asr and args.skip_asr:
                raise CutonautError("ASR_OPTIONS", "--require-asr conflicts with --skip-asr")
            model = args.model
            skip = args.skip_asr
            if not model and not skip:
                model = local_model()
                skip = not model or not importlib.util.find_spec("faster_whisper")
                if skip:
                    if args.require_asr or args.device != "auto":
                        raise CutonautError("ASR_UNAVAILABLE", "Install cutonaut[asr] and set --model to local weights", exit_code=3)
                    model = None
                    notice("Local Faster Whisper or weights unavailable. Running audio/scene analysis without transcription.")
            result = analyze(project, sources=args.source or ids or None, streams=args.stream, model=model,
                             skip_asr=skip, device=args.device, language=args.language, prompt=args.prompt,
                             allow_cpu_fallback=args.allow_cpu_fallback, refresh=args.refresh, visual_review=args.visual_review)
            if not args.full:
                manifest = project.root / "cache" / "analysis" / "manifests" / (result["analysis_id"] + ".json")
                result.update(project_id=project.id, manifest_file=str(manifest))
            return result
        if name in {"export", "evidence"}:
            from .exchange import evidence, export_package
            if name == "export":
                return export_package(project, args.analysis_id or latest_analysis(project), args.protocol,
                                      allow_media=args.allow_media)
            from .timeline import compile_plan
            request = read_json(args.request)
            timeline = compile_plan(project, read_json(args.plan)) if args.plan else None
            return evidence(project, request, args.allow_media, refresh=args.refresh,
                            model=args.model or local_model(), device=args.device, prompt=args.prompt,
                            require_explicit_model=args.model is None, language=args.language,
                            allow_cpu_fallback=args.allow_cpu_fallback, timeline=timeline)
        if name == "preview-batch":
            from .preview_batch import preview_batch
            result = preview_batch(project, [read_json(path) for path in args.plans],
                                   start_ms=args.start_ms, end_ms=args.end_ms,
                                   audio_only=args.audio_only, encoder=args.encoder)
            try:
                maintain_render_cache(project)
            except OSError as error:
                notice(f"Render cache maintenance: {error}")
            return result
        from .timeline import compile_plan
        plan = read_json(args.plan or Path("edit_plan.json"))
        timeline = compile_plan(project, plan)
        if name == "audio-preflight":
            from .audio_preflight import audio_preflight
            result = audio_preflight(project, timeline, start_ms=args.start_ms, end_ms=args.end_ms,
                                     buses=args.bus, voice_target=args.voice_target_lufs,
                                     allow_media=args.allow_media)
            try:
                maintain_render_cache(project)
            except OSError as error:
                notice(f"Render cache maintenance: {error}")
            return result
        if name == "review-cuts":
            from .timeline_review import review_cuts
            return review_cuts(project, timeline, args.cut_offset, args.count, args.radius_ms,
                               args.card, args.allow_media)
        summary = timeline.document()
        if name == "validate":
            if args.full:
                return summary
            path = project.root / "cache" / "validation" / (digest(summary) + ".json")
            with publication(path, "write validation details to"):
                write_json(path, summary)
            return {**summary, "validation_file": str(path)}
        revision_file = project.root / "plans" / (plan["plan_id"] + ".json")
        compiled_file = project.root / "compiled" / (plan["plan_id"] + ".json")
        if not revision_file.exists():
            write_json(revision_file, plan)
        write_json(compiled_file, summary)
        if name == "compile":
            return {"compiled_file": str(compiled_file), **summary}
        from .render import render
        result = render(project, timeline, preview=name == "preview", output=args.output,
                        start_ms=getattr(args, "start_ms", None), end_ms=getattr(args, "end_ms", None),
                        encoder=args.encoder, overwrite=args.overwrite,
                        allow_cpu_fallback=not args.no_cpu_fallback)
        try:
            maintain_render_cache(project)
        except OSError as error:
            notice(f"Render cache maintenance: {error}")
        return result


FIXES = {
    "CLI_ARGUMENTS": "Run cutonaut COMMAND --help and retry with the required arguments.",
    "PROJECT_NOT_FOUND": "Run cutonaut init or pass --project with an existing project path.",
    "PROJECT_EXISTS": "Use the existing project or select a fresh directory with --project.",
    "DEPENDENCY_OR_IO": "Check the path, permissions and installed dependencies, then run cutonaut doctor.",
    "UNKNOWN_RESOURCE": "Use a registered ID from cutonaut assets in the same project.",
    "PROJECT_BUSY": "Wait for the other command on this project or cancel it, then retry.",
    "UNKNOWN_ANALYSIS": "Run analyze and use the returned analysis_id.",
    "ANALYSIS_SOURCE": "Analyze all referenced sources together and update analysis_id.",
    "INVALID_JSON": "Use a UTF-8 JSON document with unique keys and finite numbers.",
    "SCHEMA_INVALID": "Correct the indicated JSON Pointer using cutonaut schema edit-plan.",
    "UNSUPPORTED_OPERATION": "Replace the operation with one supported in capabilities for this protocol version.",
    "IMMUTABLE_PLAN": "Use a new plan_id and set parent_plan_id to the original plan.",
    "MEDIA_CHANGED": "Register the changed file under a new ID and create a fresh analysis.",
    "OUTPUT_EXISTS": "Use a fresh plan ID or output path. Use --overwrite only to replace derived outputs.",
    "MISSING_TOOL": "Install FFmpeg and add ffmpeg.exe and ffprobe.exe to PATH, then run doctor.",
    "ASR_NOT_INSTALLED": "Install cutonaut[asr] in the Python environment running Cutonaut.",
    "ASR_MODEL_REQUIRED": "Supply a downloaded Faster Whisper CTranslate2 model directory with --model.",
    "ASR_FAILED": "Run doctor to inspect DLLs and local models. Install cutonaut[asr,cuda] on Windows and retry doctor --test-asr with the same model, or select --device cpu.",
    "MEDIA_PROCESS_FAILED": "Inspect the FFmpeg diagnostic, run doctor, and retry with --encoder cpu for encoder errors.",
    "DISK_SPACE": "Free disk space on the indicated volume or use another output volume.",
    "CANCELLED": "Retry the same command to reuse completed cache entries.",
}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    options = args[:args.index("--")] if "--" in args else args
    machine_mode = "--json" in options
    app = parser(machine_mode)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    # These globals can appear before or after a subcommand.
    globals_ = []
    local = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            local.extend(args[index:])
            break
        if token in {"--json", "--full", "--profile"} or token.startswith("--project="):
            globals_.append(token)
        elif token in {"--project", "-p"} and index + 1 < len(args):
            globals_.extend(args[index:index + 2])
            index += 1
        else:
            local.append(token)
        index += 1
    try:
        parsed = app.parse_args([*globals_, *local])
        check_result_options(parsed)
        profile = None
        if parsed.profile:
            from .performance import PipelineProfile

            if parsed.command not in {"analyze", "evidence", "review-cuts", "preview", "preview-batch",
                                      "render", "audio-preflight", "doctor", "tts"}:
                raise CutonautError("CLI_ARGUMENTS", "--profile requires an analysis, review or render command")
            with PipelineProfile() as profile:
                result = execute(parsed)
        else:
            result = execute(parsed)
        if not parsed.full:
            result = compact_result(parsed, result)
        if profile is not None:
            result["performance"] = profile.report()
        if parsed.command == "guide" and "guide" in result and not machine_mode:
            print(result["guide"], end="")
        elif parsed.command == "skill" and "skill" in result and not machine_mode:
            print(result["skill"], end="")
        else:
            if machine_mode:
                if isinstance(result, dict):
                    result = {"ok": True, **result}
                    if not parsed.full:
                        result["ok"] = True
                else:
                    result = {"ok": True, "data": result}
            detailed = parsed.full or parsed.command in {"schema", "examples", "guide"}
            print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2 if detailed else None,
                             separators=None if detailed else (",", ":")))
        return 0
    except KeyboardInterrupt as failure:
        error = CutonautError("CANCELLED", "Operation cancelled", exit_code=130)
        error.report_file = getattr(failure, "report_file", None)
    except CutonautError as failure:
        error = failure
    except (OSError, ImportError, UnicodeError) as failure:
        error = CutonautError("DEPENDENCY_OR_IO", str(failure), exit_code=3)
        error.report_file = getattr(failure, "report_file", None)
    except Exception as failure:
        error = CutonautError("INTERNAL_ERROR", f"{type(failure).__name__}: {failure}", exit_code=1)
    detail = error.diagnostic()
    if (report_file := getattr(error, "report_file", None)) and "--full" not in globals_:
        detail["report_file"] = report_file
    detail["suggested_fix"] = FIXES.get(error.code, "Check the diagnostic, project status and capabilities before retrying.")
    if machine_mode:
        print(json.dumps({"ok": False, "errors": [detail]}, ensure_ascii=False))
    else:
        notice(f"{error.code} {error.path}: {error}")
    return error.exit_code
