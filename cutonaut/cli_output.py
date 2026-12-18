from pathlib import Path

from .common import CutonautError


PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


def field_option(parser):
    parser.add_argument("--fields", help="comma-separated field names; dots select nested keys")


def collection_options(parser, fields=True):
    if fields:
        field_option(parser)
    parser.add_argument("--limit", type=int, help=f"page size, 1..{MAX_PAGE_SIZE} (default {PAGE_SIZE})")
    parser.add_argument("--offset", type=int, help="zero-based page offset")


def check_result_options(args):
    fields = getattr(args, "fields", None)
    collection = getattr(args, "collection", None)
    limit = getattr(args, "limit", None)
    offset = getattr(args, "offset", None)
    paging = limit is not None or offset is not None
    if args.full and (fields is not None or collection is not None or paging):
        raise CutonautError("CLI_ARGUMENTS", "--full cannot be combined with selection or pagination")
    if paging and not collection and args.command not in {"assets", "event-card"}:
        raise CutonautError("CLI_ARGUMENTS", "Pagination requires --collection")
    if (limit is not None and not 1 <= limit <= MAX_PAGE_SIZE) or (offset is not None and offset < 0):
        raise CutonautError("CLI_ARGUMENTS", f"Use --limit 1..{MAX_PAGE_SIZE} and a nonnegative --offset")
    if fields is not None:
        args.fields = tuple(field.strip() for field in fields.split(","))
        if any(not field or "" in field.split(".") for field in args.fields):
            raise CutonautError("CLI_ARGUMENTS", "--fields requires comma-separated field names")


def lookup(value, field):
    for part in field.split("."):
        if not isinstance(value, dict) or part not in value:
            raise CutonautError("UNKNOWN_FIELD", f"No field named {field}")
        value = value[part]
    return value


def select(value, fields):
    return {field: lookup(value, field) for field in fields}


def pick(value, *fields):
    return {field: value[field] for field in fields if field in value}


def page(rows, args):
    if not isinstance(rows, list):
        raise CutonautError("CLI_ARGUMENTS", "The selected collection must be an array")
    offset, limit = args.offset or 0, args.limit or PAGE_SIZE
    items = rows[offset:offset + limit]
    return items, {"total": len(rows), "offset": offset, "limit": limit,
                   "next_offset": offset + limit if offset + limit < len(rows) else None}


def compact_result(args, result):
    name = args.command
    if name in {"validate", "compile"}:
        return {**pick(result, "kind", "project_id", "analysis_id", "plan_id", "duration_ms", "frames",
                       "samples", "diagnostics", "validation_file", "compiled_file"),
                "timeline_items": len(result["timeline"])}
    if name == "audio-preflight":
        return {**pick(result, "report_file", "plan_id", "start_ms", "end_ms", "audio_metrics",
                       "warning_counts", "artifacts", "backend"),
                "source_fragment_count": len(result["source_fragments"]), "bus_count": len(result["buses"])}
    if name == "preview-batch":
        return {**pick(result, "package", "comparison_file", "audio_only", "start_ms", "end_ms"),
                "variants": [pick(row, "plan_id", "file", "backend", "cache") for row in result["variants"]]}
    if name in {"render", "preview"}:
        report = result["report"]
        return {**result, "report": {
            **pick(report, "project_id", "analysis_id", "plan_id", "render_id", "status", "output_duration_ms",
                   "audio_metrics", "diagnostics", "artifacts"),
            "profile": pick(report["profile"], "width", "height", "frames", "encoder",
                            "output_start_frame", "output_end_frame"),
        }}
    if name == "analyze":
        features = {key: pick(value, "status") for key, value in result["features"].items()}
        transcript = result["features"]["transcript"]
        if transcript.get("devices"):
            features["transcript"].update(pick(transcript, "devices", "fallback_reason"))
        return {**result, "features": features}
    if name == "export":
        root = Path(result["package"])
        manifest = result["manifest"]
        return {**pick(result, "package", "total_bytes", "overview_file"),
                **pick(manifest, "project_id", "analysis_id", "protocol_version"),
                "source_count": len(manifest["sources"]), "review_part_count": len(manifest["review_parts"]),
                "manifest_file": str(root / "analysis_manifest.json"),
                "capabilities_file": str(root / "capabilities.json"), "schema_file": str(root / "edit-plan.schema.json")}
    if name == "event-card":
        from .event_cards import card_summary

        fields = getattr(args, "fields", None)
        if args.action == "list":
            items, paging = page(result["items"], args)
            return {"items": [select(card, fields) if fields else card_summary(card) for card in items],
                    "page": paging}
        return select(result, fields) if fields else card_summary(result)
    if name == "review-cuts" and "response" not in result:
        return result
    if name in {"evidence", "review-cuts"}:
        response = result["response"]
        return {"package": result["package"], "cache": result["cache"], **pick(result, "page"),
                "response_file": str(Path(result["package"]) / "evidence_response.json"),
                **pick(response, "project_id", "analysis_id", "request_id", "detail", "plan_id"),
                "items": [{**pick(item, "id", "source_id", "start_ms", "end_ms", "status", "files", "warnings"),
                           **(pick(item.get("metadata", {}), "warning_counts") if item["time_space"] == "OUTPUT" else {})}
                          for item in response["items"]]}
    if name == "capabilities":
        if args.fields:
            return select(result, args.fields)
        return {**pick(result, "kind", "engine_version", "project_id", "protocol_version",
                       "supported_protocol_versions"),
                "asset_count": len(result["assets"])}
    if name == "import":
        return {"assets": [pick(row, "id", "kind") for row in result["assets"]]}
    if name == "assets":
        items, paging = page(sorted(result["assets"], key=lambda row: row["id"]), args)
        if args.fields:
            items = [select(item, args.fields) for item in items]
        else:
            items = [{**pick(item, "id", "kind", "label", "audio_streams"),
                      "duration_ms": item["metadata"].get("duration_ms")} for item in items]
        return {"assets": items, "page": paging}
    if name == "status":
        summary = {**pick(result, "project_id", "assets", "latest_analysis_id"),
                   **{f"{key}_count": len(result[key]) for key in ("analyses", "plans", "reports")}}
        if args.collection:
            items, paging = page(result[args.collection], args)
            summary.update({args.collection: items, "page": paging})
        return summary
    if name == "inspect":
        if args.collection:
            rows = result if args.collection == "." else lookup(result, args.collection)
            items, paging = page(rows, args)
            return {"collection": args.collection, "items": [select(item, args.fields) for item in items]
                    if args.fields else items, "page": paging}
        if args.fields:
            return select(result, args.fields)
        if isinstance(result, dict):
            return {**pick(result, "kind", "id", "project_id", "analysis_id", "plan_id", "render_id",
                           "status", "duration_ms", "output_duration_ms", "diagnostics", "warnings", "errors"),
                    "keys": list(result)[:25], "key_count": len(result)}
        if isinstance(result, list):
            return {"item_count": len(result)}
        return {"value_type": type(result).__name__}
    # Init and doctor are already summaries; guide, schema and examples are requested documents.
    return result
