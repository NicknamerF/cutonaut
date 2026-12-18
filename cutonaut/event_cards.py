"""Optional, project-local event cards with references to published evidence."""

from pathlib import Path

from .common import CutonautError, identifier, publication, read_json, write_json
from .contracts import validate_doc
from .timeline import require


def card_path(project, card_id):
    return project.root / "event-cards" / f"{identifier(card_id).lower()}.json"


def get_card(project, card_id):
    path = card_path(project, card_id)
    require(path.is_file(), "CARD_NOT_FOUND", f"No event card named {card_id}")
    card = read_json(path)
    require(card["card_id"] == card_id, "CARD_NOT_FOUND", f"No event card named {card_id}")
    return card


def list_cards(project, *, source=None, start=None, end=None):
    if source is not None:
        identifier(source)
        require(source in project.media and project.media[source]["kind"] == "source",
                "UNKNOWN_RESOURCE", f"Expected source ID, got {source}")
    if start is not None or end is not None:
        require(source is not None and start is not None and end is not None and 0 <= start < end,
                "CARD_RANGE", "Use a source ID and a valid half-open range")
    cards = []
    for path in (project.root / "event-cards").glob("*.json"):
        card = read_json(path)
        if source is not None and card["source_id"] != source:
            continue
        if start is not None and (card["end_ms"] <= start or card["start_ms"] >= end):
            continue
        cards.append(card)
    return sorted(cards, key=lambda row: (row["source_id"], row["start_ms"], row["end_ms"], row["card_id"]))


def validate_evidence(project, references):
    bundles = {}
    seen = set()
    for i, ref in enumerate(references):
        where = f"/evidence/{i}"
        request_id, item_id = (identifier(ref[key]) for key in ("request_id", "item_id"))
        require((request_id.casefold(), item_id.casefold()) not in seen,
                "CARD_EVIDENCE", "Duplicate evidence reference", where)
        seen.add((request_id.casefold(), item_id.casefold()))
        folder = project.root / "export" / "evidence" / request_id
        if request_id not in bundles:
            path = folder / "evidence_response.json"
            require(path.is_file(), "CARD_EVIDENCE", "Evidence request has no published response", where)
            response = read_json(path)
            validate_doc(response, "evidence_response")
            require(response["project_id"] == project.id and response["request_id"] == request_id,
                    "CARD_EVIDENCE", "Evidence identity does not match this project and request", where)
            bundles[request_id] = {row["id"]: row for row in response["items"]}
        item = bundles[request_id].get(item_id)
        require(item and item["status"] in {"ready", "partial"} and item["files"],
                "CARD_EVIDENCE", "Evidence item has no available result", where)
        require(all(Path(name).name == name and (folder / name).is_file() for name in item["files"]),
                "CARD_EVIDENCE", "Evidence artifact is missing or invalid", where)


def save_card(project, card):
    validate_doc(card, "event_card")
    require(card["project_id"] == project.id, "WRONG_PROJECT", f"Expected project_id {project.id}")
    card_id = card["card_id"]
    path = card_path(project, card_id)
    with project.lock_at(project.root):
        project.reload()
        entry = project.resource(card["source_id"], ("source",), "/source_id")
        require(card["start_ms"] < card["end_ms"] <= entry["metadata"]["duration_ms"], "CARD_RANGE",
                "A card must cover a nonempty interval within its source", "/end_ms")
        previous = read_json(path) if path.is_file() else None
        current = previous["revision"] if previous else 0
        if (previous and previous["card_id"] != card_id) or card.get("revision", 0) != current:
            raise CutonautError("CARD_REVISION_CONFLICT", f"Expected revision {current} for {card_id}",
                                "/revision", exit_code=4)
        validate_evidence(project, card.get("evidence", ()))
        seen = set()
        for i, link in enumerate(card.get("links", ())):
            where = f"/links/{i}/card_id"
            target = link["card_id"]
            pair = target, link["relation"]
            require(target.casefold() != card_id.casefold() and pair not in seen,
                    "CARD_LINK", "Links must be distinct and refer to other cards", where)
            get_card(project, target)
            seen.add(pair)
        published = {**card, "revision": current + 1}
        validate_doc(published, "event_card")
        project.assert_stable()
        with publication(path, "save event card to"):
            write_json(path, published)
        return published


def card_summary(card):
    fields = ("card_id", "revision", "source_id", "start_ms", "end_ms", "title")
    return {**{field: card[field] for field in fields},
            **{f"{group}_count": len(card.get(group, ())) for group in ("evidence", "annotations", "links")}}
