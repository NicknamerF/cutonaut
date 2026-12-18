---
name: cutonaut
description: Edit local video with the installed Cutonaut CLI. Use to analyze, trim, arrange, caption, preview, or render recordings through Cutonaut.
---

From the user's working directory, try `cutonaut --version`. If unavailable or broken, try `python -m cutonaut --version`; on Windows also try `py -m cutonaut --version` and use `py -0p` to identify a specific installed interpreter (for example `py -3.11 -m cutonaut --version`). A user install works through its Python even if Scripts is missing from PATH. If the user supplied a virtual environment, try its Python too. Keep the first working command prefix for every call.

If these checks fail, report the attempted prefix and error. Use the intended interpreter's `-m pip show cutonaut` and `-m pip check` to distinguish a missing package from missing dependencies. Ask for the installed interpreter or wheel if needed. Do not scan drives for repositories, set PYTHONPATH, or inspect source code for routine editing.

Run `cutonaut guide` using the working prefix. Use `guide topics` to list editorial topics and request one with `guide topics TOPIC --language en` or `--language ru`. Choose techniques based on the material and viewer goal. Use `catalog` and `catalog TOPIC --protocol VERSION` for CEP discovery. Use `catalog TOPIC OPERATION --schema --example --check --json` for one operation. Read full schemas only for work that needs the full document. Validate each plan against the local project. Keep originals in place and use a separate project. Register inputs, use returned IDs, construct and validate the CEP plan, render, and check the report and relevant frames or audio. A human with CLI access can run the same commands and relay the requested JSON or files.

Use `--json` with the compact default. Check the exit code, `ok`, diagnostics and per-item statuses. Read only the required fields or pages of the files referenced in the response. Use `--full` only when needed. Reply briefly in the user's language with the outcome, MP4 path and any issue affecting delivery. If blocked, give the failing command, main error and the next step.

For transcription on GPU, run `doctor --test-asr --device cuda --model DIR --json` with the chosen local model. GPU detection and a working NVENC probe do not establish ASR readiness. On failure, inspect `doctor --json` for missing DLLs and cached models. Use the same Python environment to install the documented ASR/CUDA extras and use `prepare-asr MODEL` for cached weights. Obtain permission before downloading dependencies or weights. Select `--device cuda` or `--device cpu` explicitly when requested. Use `--allow-cpu-fallback` with auto only if the user accepts CPU. Report the backend from the compact result and any fallback affecting delivery.

If the source has multiple audio streams, run `survey-audio SOURCE_ID --json` before global ASR. Compare the sampled report and optionally use `--model DIR` for speech examples. Audition likely candidates before choosing ASR or mix inputs. Quiet samples and matching sampled PCM alone are insufficient to discard a stream.

Use analysis and evidence cache counters to identify repeated work. Refresh only the required feature. Check `cache info` before maintenance. Pruning analysis data may require rerunning analysis before using an old revision for evidence or export.

For evidence immediately after import, use `examples local-evidence-request` and omit `analysis_id`. Request several bounded SOURCE intervals in one JSON file. Use `--allow-media` for local images and excerpts, or choose local weights and device for word timings. Read the contact sheet index for decoded frame timestamps.

Use Semantic Zoom to control how much evidence you read. Start with `export` and `overview_file` for full-source navigation. Request neighboring intervals or denser sheets and clips with local `evidence` before selecting edit boundaries. Set `"detail": "exact"` for short intervals around candidate cuts and read native-frame visual cues, quiet spans and estimated word times. Verify comedic setup and payoff from the nearby dialogue and media; automated cues can miss both.

Use `overview_file` to locate bins with flagged ASR segments. To compare a second local model, keep the baseline `analysis_id` and batch `transcript_comparison` evidence items with one `stream_index` per item. Use `evidence REQUEST --model DIR --device cpu --language ru --prompt 'names or terms'`. Read both readings and check unclear passages against an excerpt. Decoder probabilities and lexical agreement are advisory.

For a passage worth auditioning use `audio_events` evidence with the audio stream index. Level changes, quiet spans, near-full-scale windows and spectral shifts describe the selected mono mix. Add a baseline `analysis_id` for available ASR review flags. Confirm laughter, overlapping speech, interruptions, background causes and intelligibility against the recording.

For global visual activity opt into `analyze --visual-review`. Inspect overview bins and representative SOURCE timestamps. Request `visual_metrics` for luma changes, black/static/repeated samples and representatives. Use `adaptive_contact_sheet` with `max_frames` and `--allow-media` to see labeled frames around strong changes. Use exact detail for a short interval and verify the decoded timestamp. The measurements can respond to motion, edits and lighting.

For optional narrative context, generate an `event-card` example and consult its schema. Save SOURCE ranges with evidence item IDs, put hypotheses in annotations with uncertainty, and link existing cards with a hypothesized relationship. Use the returned revision when updating. Read compact, optionally filtered pages with `event-card list`, and retrieve the full card with `event-card get ID --full`. A comedy chain can use cards for setup, event, reaction and conclusion.

For rough-cut review, use `review-cuts PLAN.json --count 10 --json` and page with `--offset`. Pass `--allow-media` for PNGs and a pre-master mix, and `--card ID` to check range coverage of annotated context. For a chosen interval use `evidence REQUEST --plan PLAN` with `plan_id` and `output_review` items in OUTPUT milliseconds. Inspect the item timeline JSON for SOURCE mapping, transcript, card coverage and technical warnings. Assess continuity and intent by watching and listening.

For A/B decisions, create complete CEP variants and call `preview-batch A.json B.json --start-ms START --end-ms END --json`. Set `--audio-only` to compare lossless pre-master mixes without video. Open the comparison manifest and audition candidates at matched settings. Pick the preferred variant before saving an edit revision.

Run `audio-preflight PLAN --json` before expensive video rendering. Use `--bus ID` to measure a declared dialogue or music bus and `--voice-target-lufs -23` for optional source-level gain suggestions. Read gain constraints and audition the retained M4A with `--allow-media`. Choose independent stream gains or audio item processing explicitly. For CEP 1.2, audition `peak_strategy: limit` only when extra peak limiting suits the edit.

For a slow local pipeline, rerun equivalent commands with `--profile --json`; record cold versus warm cache, stage durations and the actual backend. Compare the same sources, ranges and settings. Python peak RSS describes the coordinator, and available CUDA ASR memory is a worker snapshot. NVENC identifies the encoding backend. Composition and mixing can still run on CPU.

For local narration use `tts voices --json`, `tts doctor --test --json` and `tts synth --voice ID --language LANG --text-file FILE --json`. Use the returned registered audio asset in CEP. Run `tts prepare ID --allow-download` only when model downloading is authorized.

Use `benchmark run NEW_DIR --trials 3 --json` for repeatable technical measurements. Match fixture, settings and hardware when using `benchmark compare`. Keep field projects and their analytical artifacts private. Use `docs/BENCHMARKS.md` for the separate human review rubric.

Use `catalog picture visual.exposure --check --json`, `catalog picture visual.lut3d --check --json` or `catalog sound audio.peak-limit --check --json` when planning those operations on a new FFmpeg installation.
