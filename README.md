[English](README.md) | [Русский](README.ru.md)

# Cutonaut

The open-source video editing engine built for AI agents.

**AI directs. Your hardware renders.**

## Overview

Cutonaut registers media, analyzes footage and audio, optionally transcribes speech, and renders a validated JSON edit plan to MP4. An external AI agent makes editorial decisions. Cutonaut executes them locally and reports the result.

- **Agent-first.** Machine-readable output and diagnostics let agents run the edit and revise it.
- **Local-first.** Media processing, optional speech recognition, and rendering run on your machine.
- **CLI-first.** The workflow runs in a terminal without a graphical interface.
- **Declarative-first.** A versioned JSON plan describes the edit using registered media IDs.
- **Non-destructive.** Source media stays intact. Renders and plan revisions are separate artifacts.
- **Model-independent.** Any external agent that can work with CEP can prepare the plan. No specific LLM or provider is required.
- **Minimal manual work.** Provide the media and editing brief. An agent with terminal access can handle analysis, validation, previews, and rendering.

## Key Features

- Local media registry with fingerprints and analysis revisions.
- Scene-change detection, audio measurements, and optional word-level transcription with Faster Whisper.
- Analysis packages and targeted evidence requests for transcripts, measurements, contact sheets, and short excerpts. Media excerpts require explicit permission on the CLI.
- Range previews, final MP4 renders, and render reports that an agent can use to revise the edit.

## How It Works

Cutonaut analyzes registered media and exports a package. The agent uses the package and the editing brief to write an edit plan. Cutonaut validates and compiles the plan before rendering. The agent can review the preview and report and submit a revised plan.

```mermaid
flowchart LR
    A["Media and brief"] --> B["Local analysis"]
    B --> C["Analysis package"]
    C --> D["External agent"]
    D --> E["JSON edit plan"]
    E --> F["Local validation and render"]
    F --> G["Preview, MP4, and report"]
    G -.-> D
```

## Installation

Install with Python 3.11. See the hardware requirements below for FFmpeg and GPU setup.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c requirements-win311.txt ".[asr,test]"
$cutonaut = ".\.venv\Scripts\cutonaut.exe"
& $cutonaut doctor --json
```

For editing and measurements without speech recognition, install `.` without the `asr` extra. On newer Python versions, use `pip install ".[asr,test]"` without the Windows 3.11 constraints file.

## Quick Start

The demo creates synthetic footage, an analysis package, a plan, a preview, a final MP4, a render report, and a separate keyframe demo.

```powershell
.\.venv\Scripts\python.exe examples\demo.py cutonaut-demo
```

For your own footage, follow the cycle below. Save the agent's response as `edit_plan.json` before running `validate`.

```powershell
& $cutonaut -p "Мой проект" analyze --input "D:\Видео\Встреча друзей.mp4" --language ru --require-asr --json
& $cutonaut -p "Мой проект" export --json
& $cutonaut -p "Мой проект" validate edit_plan.json --json
& $cutonaut -p "Мой проект" preview edit_plan.json --start-ms 0 --end-ms 10000 --json
& $cutonaut -p "Мой проект" render edit_plan.json --json
```

Operational commands return compact JSON summaries. With `--json`, read the artifact paths in the reply or use field selection and pagination. Add `--full` to recover the previous detailed response. See [CLI output and pagination](docs/CLI.md).

Choose preview bounds within the edited duration or omit them to preview the entire cut. `analyze --require-asr` fails if local weights or dependencies are missing. Without that flag, analysis can continue with audio and scene measurements and report transcription status. Use `analyze --skip-asr` to explicitly skip recognition.

On Windows, new render and preview files, delivery sidecars, and evidence bundles inherit permissions from their destination. Each render file is published by an atomic rename. The evidence bundle is renamed as a directory. With `--json`, destination creation and publication failures use the `OUTPUT_PUBLICATION` diagnostic. A render can leave files that were already published before a later file failed.

Project commands use OS locks on `.cutonaut.lock` and the legacy `.crabcut.lock` so older installations can safely share a project. Both files are kept between commands.

## AI Agent Integration

Run `cutonaut guide topics` for the editing index, then `cutonaut guide topics sound` (or `--language ru`) for one topic. `cutonaut examples sound-bridge` gives a CEP 1.2 J/L-cut plan. Bind the project, analysis, source and stream IDs to a local recording at least three seconds long.

With terminal access, an agent can run the CLI directly and read JSON results or errors from stdout. In a manual handoff, send the agent the directory returned by `export` and save its reply as an edit plan. An external service receives the files you share with it. Review exported transcripts and evidence before sharing them.

For a revision, save a complete new plan with a new `plan_id` and set `parent_plan_id` to the previous saved plan's ID. Reuse the same `analysis_id`. The transcript files stay as they are.

See the [agent workflow](AGENT_GUIDE.md) and [CLI reference](docs/CLI.md).

After installing the wheel, run these commands from any folder with recordings. Use the Python module invocation below if Scripts is missing from PATH.

```text
cutonaut guide
cutonaut capabilities --json
cutonaut schema edit-plan
cutonaut examples
cutonaut examples edit-plan
```

### Install a wheel on Windows

Use the actual wheel path. To build the wheel from a checkout, run `python -m pip wheel --no-deps --wheel-dir dist .`.

```powershell
py -3.11 -m pip install --user --upgrade "C:/path/to/cutonaut-0.1.0-py3-none-any.whl"
cutonaut --version
py -3.11 -m cutonaut --version
py -3.11 -m cutonaut doctor --json
py -3.11 -m cutonaut skill --install "$HOME/.agents/skills"
```

When `cutonaut` is missing from PATH, use the same Python that installed the wheel and substitute `py -3.11 -m cutonaut` in every command. With a virtual environment, omit `--user` and use its Python. If the module fails to start, use `py -0p` to identify interpreters and run `py -3.11 -m pip show cutonaut` and `py -3.11 -m pip check`. The doctor's `installation` section reports the active Python, package path, PATH launcher and Scripts directories. Its media checks report FFmpeg and FFprobe separately.

From any working directory, use `guide`, `capabilities --json`, `schema edit-plan` and `examples edit-plan` to read the installed references. The engine is usable by any CLI client or by a person relaying CLI results.

The last command installs the bundled [skill](cutonaut/SKILL.md) for Codex. After upgrading the wheel, repeat it to replace that skill file with the bundled version. Select the skill or invoke `$cutonaut` in Codex. Start a new session if necessary. For other clients, supply their skills directory or use `cutonaut skill` to print the Markdown.


## JSON Editing Protocol

Use `cutonaut catalog`, then `cutonaut catalog picture --protocol 1.2`. Request one operation with `cutonaut catalog picture visual.blur --schema --example --check --json`. The version filters the shipped CEP schema. `--check` reports missing local FFmpeg filters. Insert `example` at the reported `location` in a full plan, bind registered IDs and validate the plan. Exposure, Cube LUTs and peak limiting require the matching FFmpeg filters.

Cutonaut Edit Protocol (CEP) defines analysis manifests, capabilities, edit plans, evidence requests and responses, and render reports. The engine compiles CEP 1.0, 1.1, and 1.2 into a common timeline model. Plans refer to registered media IDs and use integer milliseconds at the protocol boundary. The installed engine's capabilities determine which operations are available.

See the [protocol guide](docs/PROTOCOL.md), [edit plan schema](cutonaut/schemas/edit-plan.schema.json), [basic plan](cutonaut/examples/edit_plan.json), and [keyframe plan](cutonaut/examples/keyframes.json).

Open projects created before the rename with `cutonaut -p PROJECT status --json`. See the [migration notes](docs/PROTOCOL.md#совместимость-после-переименования).

## Supported Editing Operations

- Cuts, reordering, cropping, zoom, fades, and video retiming with freeze, reverse, and speed ramps.
- Layered video, images, solids, and text. Keyframes for geometry, opacity, masks, and supported effects. Rectangular and elliptical masks with feathering.
- Crossfade, wipe, slide, push, and RGB blend modes. Color grading, exposure, Cube LUTs, static corner pin, Gaussian blur, and directional blur.
- Text spans, timed word highlighting, and numeric counters. Text boundaries follow Unicode 16.0.0 extended grapheme cluster rules. CEP offsets count Unicode code points.
- Independent audio tracks, J/L cuts, gain and pan automation, bus ducking, EQ, light denoising, compression, delay, reverb, and pitch shift where supported.
- Nested sequences, chapters, SRT/VTT sidecars, stills, and pre-master WAV stems.

Availability depends on the CEP version and FFmpeg build. See [implementation status](IMPLEMENTATION_STATUS.md) for verified coverage.

## Hardware Requirements

Use 64-bit Python 3.11 or later and put `ffmpeg.exe` and `ffprobe.exe` on PATH. The FFmpeg build needs `libx264`, `drawtext`, and `loudnorm`. Pitch shift requires `rubberband`. NVENC requires a compatible NVIDIA driver.

`doctor --json` reports GPU detection (`gpus`, `cuda_devices`), a one-frame FFmpeg NVENC encode (`nvenc`), and ASR model and CUDA DLL inventory (`asr`). Use `doctor --test-asr --model DIR --device cuda --json` for a short inference with the selected model. A detected GPU can have working NVENC while ASR is missing cuBLAS. The probe checks inference, while transcription quality and memory usage depend on the recording and model.

For analysis, `--device cuda` requires CUDA and `--device cpu` selects CPU. With the default `--device auto`, add `--allow-cpu-fallback` only if CPU is acceptable. Analysis probes before processing and announces the selected backend on stderr. A failure during transcription stops the run and preserves completed chunks. CPU and CUDA transcripts have separate checkpoints. The compact response and manifest record the devices actually used. For preview and render, use `--encoder nvenc` or `--encoder cpu` to require an encoder. Auto encoding allows CPU fallback by default. Add `--no-cpu-fallback` to require NVENC in auto mode. The report records the selected codec.

### Prepare ASR dependencies and models

In the Python environment that runs Cutonaut, install the Windows CUDA extras after authorizing downloads of about 1.3 GB of NVIDIA libraries. CUDA 12 cuBLAS and cuDNN 9 come from separate NVIDIA wheels. Cutonaut discovers them in the Python installation, including the user site. Existing driver/toolkit installs can supply DLLs via PATH or `CUTONAUT_CUDA_DLL_DIRS` (semicolon-delimited). [Faster Whisper GPU setup](https://github.com/SYSTRAN/faster-whisper#gpu).

```powershell
python -m pip install "cutonaut[asr,cuda]==0.1.0"
cutonaut prepare-asr tiny
cutonaut prepare-asr tiny --allow-download
cutonaut doctor --test-asr --device cuda --json
```

`prepare-asr` first checks the local Hugging Face cache. `--allow-download` explicitly permits network access for the selected model. Choose `tiny`, `base`, `small` or `large-v3-turbo`. For offline setup, use `python -m pip install --no-index --find-links WHEELHOUSE "cutonaut[asr,cuda]==0.1.0"` with the required wheels already staged. Supply a complete model directory with `--model` or `CUTONAUT_ASR_MODEL`, or point `HF_HUB_CACHE` at a prepared Hugging Face cache. The model directory must include `model.bin`, `config.json`, `tokenizer.json` and the model vocabulary. Ordinary analysis and doctor use local files.

### Local narration

Optional local narration uses Piper on CPU. Install `cutonaut[tts]`, run `cutonaut tts voices --json`, then prepare an approved voice with `cutonaut tts prepare ru_RU-denis-medium --allow-download --json`. Verify it with `cutonaut tts doctor --test --json`. Run `cutonaut -p PROJECT tts synth --voice ru_RU-denis-medium --language ru --text-file narration.txt --json`. Use the returned audio asset ID in `audio_bed` or a composition audio item. See the [TTS guide](docs/TTS.md) for synthesis parameters and voice provenance.

## Current Limitations

The main video output is H.264 in MP4. Audio retiming supports positive constant rates per segment. Transcription timestamps are estimates. Editable transcripts and automatic subtitle assembly from ASR are unavailable. The new animation path has yet to be benchmarked at 4K. See [implementation status](IMPLEMENTATION_STATUS.md).

## Roadmap

The [specification](Cutonaut_SPEC.md) describes proposed work on optical-flow frame sampling, stabilization, polygon and matte masks, color scopes, HDR tone mapping, and multicamera synchronization. These proposals have no release dates.

## Contributing

Follow the [development guidelines](AGENTS.md). Update both README files together when functionality changes. Run the tests and regenerate schemas when changing the command registry.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m cutonaut.contracts
```

## License

Cutonaut is licensed under the [GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`).

The engine's license does not by itself apply to your source footage or rendered edits. Any rights and obligations attached to material used in an edit continue to apply. See the [third-party license audit](docs/THIRD_PARTY_LICENSES.md) for dependency terms and redistribution findings.

### Audio stream survey

Run `cutonaut survey-audio SOURCE_ID --json` after import to compare up to five samples of at most five seconds per audio stream. Open `survey_file` for levels, silence, sampled PCM matches and recommendations. Add `--model DIR --device cpu` for optional speech examples using local weights. Audition candidates before setting `analyze --stream INDEX` and selecting tracks for the final mix.

### Analytics cache

`analyze --json` reports hits and misses per computed feature. Use repeatable `--refresh visual|audio|asr` with `analyze` or `--refresh frames|local` with `evidence`. Run `cutonaut cache info --json` for project usage and `cutonaut cache prune --group validation --max-bytes 0 --json` to clear validation details. Set a positive byte budget to prune oldest files until usage fits. Pruned analysis data can be regenerated by rerunning the matching analysis.

### Evidence before global analysis

After `cutonaut init` and `cutonaut import FILE`, use `cutonaut examples local-evidence-request` as a template. Fill in registered IDs and SOURCE ranges in integer milliseconds. Omit `analysis_id` and run `cutonaut evidence REQUEST.json --json`. Add `--allow-media` for frames, contact sheets and excerpts, or `--model DIR --device cpu` for local word transcripts. Use `stream_index` to investigate an isolated stream before committing to an analysis or mix.

### Semantic Zoom

1. **Global.** Run `cutonaut export ANALYSIS_ID --json` and read `overview_file` for up to 24 time bins per source with scene counts, audio peaks, quiet windows and transcript counts. The manifest links the existing ASR review parts. Add `--allow-media` for up to 12 sparse frames per source in a separate local export.
2. **Local.** Use `cutonaut evidence REQUEST.json --json` for selected intervals, neighboring lines, denser sheets or excerpts. Omit `analysis_id` for direct measurement.
3. **Exact.** Set `"detail": "exact"` and omit `analysis_id` to investigate up to 10 seconds per item and 60 seconds per batch. Audio windows are 20 ms, pause candidates span at least 80 ms, and the scene heuristic examines native decoded frames. Requested contact sheet steps can be as short as 20 ms. Frame timing follows source PTS and word timing remains estimated. Use the returned cues and media to choose edit points.

### Refine speech recognition

Run `cutonaut analyze --source SOURCE --stream 2 --model TINY_DIR --device cpu --language en --json` for the first pass. Look for `flagged_transcript_segments` in the exported overview. Set the request’s `analysis_id` to the baseline ID and batch `transcript_comparison` items with source ID, audio `stream_index` and half-open SOURCE intervals. Run `cutonaut evidence request.json --model SMALL_DIR --device cpu --language en --prompt "names and terms" --json`. Each saved JSON file contains both readings and token similarity. A cached range can be reused, and the original revision stays intact. Probabilities, review flags and word times need listening checks. See [Evidence CLI](docs/CLI.md).

### Review audio events

Request `audio_events` with an audio `stream_index` via `cutonaut evidence request.json --json`. It locates quiet spans, abrupt RMS changes, near-full-scale samples and sustained shifts in spectral balance. Exact detail uses 20 ms level windows. An optional baseline `analysis_id` supplies ASR review flags. Global overview bins summarize level changes and near-full-scale windows from the existing analysis. These cues describe the selected mono mix. Laughter, shouts, interruptions, overlapping speech, speaker identity, background sources and emotions require separate assessment. No diarization weights are needed. See [Evidence CLI](docs/CLI.md).

### Review visual activity

Add `--visual-review` to `cutonaut analyze` for per-bin activity and representative frames in the exported overview. Request `visual_metrics` for adjacent-frame luma differences, black sampling runs, static and repeated samples, and representative SOURCE times. Use `adaptive_contact_sheet` with `max_frames` and `cutonaut evidence request.json --allow-media --json` for a timestamp-labeled sheet with denser coverage near strong changes. Exact detail measures native decoded frames in a short range. Lighting, cuts and camera movement can all change luma. OCR and visual embeddings are optional candidates outside this implementation. See [Evidence CLI](docs/CLI.md).

### Save event cards

Use `cutonaut examples event-card` and `cutonaut schema event-card` to prepare a card. Give it a registered source, half-open SOURCE range and optional evidence references by request and item ID. Store agent annotations and proposed relationships with explicit uncertainty. Save with `cutonaut event-card save card.json --json`, read a compact list with `cutonaut event-card list --source SOURCE --limit 10 --json`, or fetch a document with `cutonaut event-card get CARD --full --json`. To update, include the current revision. Cards can describe setup, event, reaction and conclusion, and editing works without them. See [Evidence CLI](docs/CLI.md).

### Review the rough cut

Run `cutonaut review-cuts PLAN.json --count 10 --radius-ms 1250 --json` to page through source joins. Add `--allow-media` for decoded PNG frames and the post-bus, pre-master WAV mix or `--card EVENT_ID` to check SOURCE coverage of an event and its linked setup. Inspect each item's timeline JSON for both clocks and projected words from the plan's saved analysis.

For an arbitrary interval use `cutonaut evidence REQUEST.json --plan PLAN.json --allow-media --json`. Set `plan_id` and use items such as `{"id":"join","type":"output_review","start_ms":1000,"end_ms":3500}`. Each item may cover up to 10 seconds, with 60 seconds per batch. Warning counts in the compact output flag potential clipped words or utterances, abrupt audio, long quiet spans, reused source ranges and near-black frames. Audition the evidence and judge the context before revising the cut.

### Compare draft variants

`cutonaut preview-batch A.json B.json --start-ms 1000 --end-ms 6000 --json` publishes aligned review MP4s and a comparison manifest for two to eight CEP plans. Add `--audio-only` for float WAVs without video rendering. Use full variant plans to change edit boundaries, lead-ins, transitions, titles, speed, effects or balance. The comparison uses a common output window and profile with audio before mastering, and reuses compatible video and audio cache entries. Plan files and saved revisions stay intact.

### Audio preflight and dialogue levels

`cutonaut audio-preflight PLAN.json --voice-target-lufs -23 --json` measures each used input stream and fragment, the pre-master mix and decoded AAC. Select an OUTPUT interval with `--start-ms` and `--end-ms`, add `--bus speech` for a declared bus and `--allow-media` to keep the mastered M4A. The report includes LUFS, dBTP, LRA where measurable, large pre-master RMS changes and the reasons that constrain gain. Voice target suggestions are gain offsets for audition.

For CEP 1.2 clip timelines, use `"stream_gains":[{"stream_index":1,"gain_db":-3}]` on a clip to balance streams before averaging. In a composition, select streams on independent audio items with gain, EQ, compression or denoise as requested. Independent audio placement supports J/L cuts, and buses support automation and ducking. The default `master_audio.peak_strategy` is `preserve`. Set `"peak_strategy":"limit"` with two-pass normalization and the limiter enabled to allow more gain before peak limiting. Compare the decoded results before choosing that processing.

### Benchmark a local run

Run `cutonaut benchmark run RUN_DIR --encoder cpu --trials 3 --json` for a synthetic technical baseline. Use `--encoder nvenc` for hardware encoding and `cutonaut benchmark compare BASELINE.json CANDIDATE.json --json` for matched versions. See the [benchmark guide](docs/BENCHMARKS.md) for private fixtures, optional CPU/CUDA ASR, and a human review rubric.

### Profile a local run

Add `--profile --json` to `analyze`, `evidence`, `review-cuts`, `preview`, `preview-batch`, `audio-preflight`, `render` or `doctor`. The output includes wall-clock durations, stage call counts, backends actually used, Python's peak RSS and a CUDA ASR process VRAM sample when the driver exposes it. For comparable measurements, distinguish cold and warm caches. Dense SOURCE contact sheets share bounded decoding passes, and analytics can share a mono PCM decode when their source, stream and interval match exactly.
