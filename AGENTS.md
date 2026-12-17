# Cutonaut development

- Keep the engine local, noninteractive and CLI-first. Keep application logic callable independently of the CLI.
- Read `Cutonaut_SPEC.md` and `Cutonaut_JSON_Functions.md` when changing Cutonaut Edit Protocol (CEP) semantics. Project requirements prioritize a headless workflow and the capabilities of the installed engine.
- Keep media immutable. Plans use registered IDs. Never pass plan strings as shell syntax, paths, FFmpeg commands or expressions.
- Keep schema generation, semantic validation, compilation, rendering and capabilities consistent. Regenerate the JSON schemas with `python -m cutonaut.contracts` after changing the command registry.
- Keep protocol numbers and integer milliseconds at the boundary. Compile positions using rational time and one global output frame and sample grid.
- Verify effects against decoded frames or audio, not only return codes. Use FFmpeg fixtures and local synthetic speech. Keep private recordings outside tests.
- Run `python -m pytest -q` before calling work complete. Record exact coverage and known limitations in `IMPLEMENTATION_STATUS.md`.
- Update both `README.md` and `README.ru.md` in the same change whenever project functionality changes. Keep their technical content, commands and examples in sync.
