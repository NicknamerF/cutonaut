import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

from . import __version__
from .common import CrabError, notice, read_json, write_json
from .contracts import VERSIONS, capabilities
from .media import MEDIA_SUFFIXES, hardware, probe, summarize
from .project import Project


class Parser(argparse.ArgumentParser):
    machine_mode = False

    def error(self, message):
        raise CrabError("CLI_ARGUMENTS", message)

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
    commands = root.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, summary):
        sub = commands.add_parser(name, help=summary, description=summary)
        sub.machine_mode = machine_mode
        return sub

    doctor = command("doctor", "Probe FFmpeg, encoders, GPU, and ASR dependencies.")
    doctor.add_argument("--test-asr", action="store_true", help="run short inference using local weights")
    doctor.add_argument("--model", type=Path, help="override the detected local model for --test-asr")
    doctor.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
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
    command("assets", "List registered resources and technical metadata.")
    task = command("analyze", "Resume local audio/scene analysis and optional Faster Whisper transcription.")
    task.add_argument("--source", action="append", help="analyze only these registered IDs; repeatable")
    task.add_argument("--stream", type=int, action="append",
                      help="override selected audio stream(s) for one source; repeatable")
    task.add_argument("--input", type=Path, action="append", default=[], help="automatically register source; repeatable")
    task.add_argument("--model", type=Path, help="local CTranslate2 Faster Whisper model directory")
    task.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    task.add_argument("--language", help="language code, e.g. ru; autodetection by default")
    task.add_argument("--prompt", help="local vocabulary hint passed to ASR")
    task.add_argument("--skip-asr", action="store_true", help="measure audio and scenes without ASR")
    task.add_argument("--require-asr", action="store_true", help="fail if a local ASR engine and model cannot be used")
    export = command("export", "Write a path-free editor package with manifest, review parts and current schema.")
    export.add_argument("analysis_id", nargs="?", help="defaults to most recently saved analysis")
    export.add_argument("--protocol", choices=VERSIONS, default="1.1")
    request = command("evidence", "Answer a bounded evidence request using local project data.")
    request.add_argument("request", type=Path)
    request.add_argument("--allow-media", action="store_true", help="permit local thumbnails and media excerpts")
    command("capabilities", "Return the supported operations and hardware profile.")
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
            sub.add_argument("--overwrite", action="store_true", help="replace existing derived outputs")
        if name == "preview":
            sub.add_argument("--start-ms", type=millis)
            sub.add_argument("--end-ms", type=millis)
    inspect = command("inspect", "Read a local JSON artifact, registered resource, or media probe.")
    inspect.add_argument("target", help="resource ID or existing media/JSON file")
    command("status", "Report registered media, analysis IDs and saved plan revisions.")
    return root


def find_project(explicit):
    if explicit:
        return explicit
    current = Path.cwd()
    return next((path for path in (current, *current.parents) if (path / "project.json").is_file()), current)


def local_model():
    if value := os.environ.get("CUTONAUT_ASR_MODEL", os.environ.get("CRABCUT_ASR_MODEL")):
        return Path(value)
    hf_home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    cache = Path(os.environ.get("HF_HUB_CACHE", hf_home / "hub"))
    for size in ("large-v3-turbo", "small", "base", "tiny"):
        model = cache / f"models--Systran--faster-whisper-{size}"
        candidates = sorted((model / "snapshots").glob("*"), reverse=True)
        if (model / "refs" / "main").is_file():
            ref = (model / "refs" / "main").read_text(encoding="ascii").strip()
            if ref.isalnum():
                candidates.insert(0, model / "snapshots" / ref)
        for path in candidates:
            if (path / "model.bin").is_file() and (path / "tokenizer.json").is_file():
                return path
    return None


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
        raise CrabError("UNKNOWN_ANALYSIS", "No analysis yet. Run cutonaut analyze first.")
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
    if name == "doctor":
        machine = dict(hardware())
        filters = machine.pop("filters")
        machine["editing_filters"] = {key: key in filters for key in
                                      ("drawtext", "loudnorm", "atempo", "rubberband", "lut3d", "exposure")}
        model = args.model or local_model()
        if args.test_asr:
            if not model:
                raise CrabError("ASR_MODEL_REQUIRED", "Use --model to select local Faster Whisper weights", exit_code=3)
            from .analysis import verify_asr
            machine["asr_probe"] = verify_asr(model, args.device)
        return {**machine, "local_asr_model": bool(model), "engine_version": __version__}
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
    with project.lock_at(project.root):
        project.reload()
        if name == "import":
            if len(args.media) > 1 and (args.media_id or args.label):
                raise CrabError("CLI_ARGUMENTS", "--id and --label require exactly one media path")
            return {"assets": [project.register(path, args.kind, args.media_id, args.label, args.stream)
                               for path in args.media]}
        if name == "assets":
            return {"assets": [project.public(entry) for entry in project.media.values()]}
        if name == "capabilities":
            return capabilities(hardware(), project)
        if name == "status":
            return {"project_id": project.id, "assets": len(project.media),
                    "analyses": sorted(path.stem for path in
                                       (project.root / "cache" / "analysis" / "manifests").glob("*.json")),
                    "plans": sorted(path.stem for path in (project.root / "plans").glob("*.json")),
                    "reports": sorted(path.name for path in (project.root / "output").glob("*.report.json"))}
        if name == "inspect":
            if args.target in project.media:
                return project.public(project.resource(args.target, ("source", "audio", "video", "image", "lut3d")))
            path = Path(args.target).resolve(strict=True)
            if path.suffix.lower() == ".json":
                return read_json(path, 64 * 1024**2)
            return summarize(probe(path))
        if name == "analyze":
            from .analysis import analyze
            paths = args.input
            if not paths and not any(row["kind"] == "source" for row in project.media.values()):
                paths = sorted(path for path in (project.root / "media").glob("*")
                               if path.is_file() and path.suffix.lower() in MEDIA_SUFFIXES)
            ids = import_new(project, paths)
            if args.require_asr and args.skip_asr:
                raise CrabError("ASR_OPTIONS", "--require-asr conflicts with --skip-asr")
            model = args.model
            skip = args.skip_asr
            if not model and not skip:
                model = local_model()
                skip = not model or not importlib.util.find_spec("faster_whisper")
                if skip:
                    if args.require_asr:
                        raise CrabError("ASR_UNAVAILABLE", "Install cutonaut[asr] and set --model to local weights", exit_code=3)
                    model = None
                    notice("Local Faster Whisper or weights unavailable. Running audio/scene analysis without transcription.")
            return analyze(project, sources=args.source or ids or None, streams=args.stream, model=model, skip_asr=skip,
                           device=args.device, language=args.language, prompt=args.prompt)
        if name in {"export", "evidence"}:
            from .exchange import evidence, export_package
            if name == "export":
                return export_package(project, args.analysis_id or latest_analysis(project), args.protocol)
            return evidence(project, read_json(args.request), args.allow_media)
        from .timeline import compile_plan
        plan = read_json(args.plan or Path("edit_plan.json"))
        timeline = compile_plan(project, plan)
        summary = timeline.document()
        if name == "validate":
            return summary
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
                        encoder=args.encoder, overwrite=args.overwrite)
        try:
            maintain_render_cache(project)
        except OSError as error:
            notice(f"Render cache maintenance: {error}")
        return result


FIXES = {
    "CLI_ARGUMENTS": "Run cutonaut COMMAND --help and retry with the required arguments.",
    "PROJECT_NOT_FOUND": "Run cutonaut init or pass --project with an existing project path.",
    "PROJECT_BUSY": "Wait for the other command on this project or cancel it, then retry.",
    "UNKNOWN_ANALYSIS": "Run analyze and use the returned analysis_id.",
    "ANALYSIS_SOURCE": "Analyze all referenced sources together and update analysis_id.",
    "INVALID_JSON": "Use a UTF-8 JSON document with unique keys and finite numbers.",
    "SCHEMA_INVALID": "Correct the indicated JSON Pointer using the exported schema.",
    "UNSUPPORTED_OPERATION": "Replace the operation with one supported in capabilities for this protocol version.",
    "IMMUTABLE_PLAN": "Use a new plan_id and set parent_plan_id to the original plan.",
    "MEDIA_CHANGED": "Register the changed file under a new ID and create a fresh analysis.",
    "OUTPUT_EXISTS": "Use a fresh plan ID or output path. Use --overwrite only to replace derived outputs.",
    "MISSING_TOOL": "Install FFmpeg and add ffmpeg.exe and ffprobe.exe to PATH, then run doctor.",
    "ASR_NOT_INSTALLED": "Install cutonaut[asr] in the Python environment running Cutonaut.",
    "ASR_MODEL_REQUIRED": "Supply a downloaded Faster Whisper CTranslate2 model directory with --model.",
    "ASR_FAILED": "Run doctor --test-asr with the same model. Put CUDA 12 cuBLAS and cuDNN 9 on PATH or select --device cpu.",
    "MEDIA_PROCESS_FAILED": "Inspect the FFmpeg diagnostic, run doctor, and retry with --encoder cpu for encoder errors.",
    "DISK_SPACE": "Free disk space on the indicated volume or use another output volume.",
    "CANCELLED": "Retry the same command to reuse completed cache entries.",
}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    machine_mode = "--json" in args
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
        if token == "--json" or token.startswith("--project="):
            globals_.append(token)
        elif token in {"--project", "-p"} and index + 1 < len(args):
            globals_.extend(args[index:index + 2])
            index += 1
        else:
            local.append(token)
        index += 1
    try:
        result = execute(app.parse_args([*globals_, *local]))
        print(json.dumps({"ok": True, **result} if machine_mode else result, ensure_ascii=False, indent=2))
        return 0
    except KeyboardInterrupt:
        error = CrabError("CANCELLED", "Operation cancelled", exit_code=130)
    except CrabError as failure:
        error = failure
    except (OSError, ImportError) as failure:
        error = CrabError("DEPENDENCY_OR_IO", str(failure), exit_code=3)
    except Exception as failure:
        error = CrabError("INTERNAL_ERROR", f"{type(failure).__name__}: {failure}", exit_code=1)
    detail = error.diagnostic()
    detail["suggested_fix"] = FIXES.get(error.code, "Check the diagnostic, project status and capabilities before retrying.")
    if machine_mode:
        print(json.dumps({"ok": False, "errors": [detail]}, ensure_ascii=False))
    else:
        notice(f"{error.code} {error.path}: {error}")
    return error.exit_code
