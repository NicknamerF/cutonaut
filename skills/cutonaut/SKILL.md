---
name: cutonaut
description: Edit local video with the installed Cutonaut CLI. Use for requests to analyze, trim, arrange, caption, preview, or render recordings through Cutonaut.
---

Run `cutonaut --version` and `cutonaut guide` from the user's working directory.
Follow the installed guide and discover supported operations, schemas, and examples
with the CLI. Keep the originals in place and use a separate project directory.

Discover source files locally and use the IDs returned by Cutonaut. Create the
CEP plan yourself, validate it, and render it noninteractively. Use analysis and
local evidence to choose edits that match the request. Check the render report and
relevant output frames or audio. Return the MP4 path to the user.

Use `--json` for operational commands and keep the compact default. Check
`ok`, diagnostics and per-item statuses. Read only the needed sections of the
files named by `validation_file`, `manifest_file`, `response_file` or
`report_file`. Use `--fields`, `--collection`, `--limit` and `--offset` for
targeted reads where supported. Add `--full` only when the detailed response is
needed. For capability discovery, request the relevant feature subtree.
