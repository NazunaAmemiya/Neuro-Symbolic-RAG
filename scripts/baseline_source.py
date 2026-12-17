"""Read canonical chunks and their source hierarchy for the pilot baseline."""

import json
from pathlib import Path

PACKAGE = "01_2024_TT-BKHDT"


def load_rows(chunks_root: Path, package: str):
    manifest = json.loads((chunks_root / "manifest.json").read_text(encoding="utf-8"))
    entries = [item for item in manifest if item["package_id"] == package]
    if not entries:
        raise ValueError(f"Package not found: {package}")
    rows = []
    nodes_by_document = {}
    for entry in entries:
        document_dir = chunks_root / entry["output_dir"]
        nodes_by_document[entry["document_id"]] = json.loads(
            (document_dir / "source_units.json").read_text(encoding="utf-8"))["nodes"]
        with (document_dir / "chunks.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if row["display_text"].strip():
                    rows.append(row)
    return entries, rows, nodes_by_document


def breadcrumb(row: dict, nodes: dict) -> str:
    parts = [Path(row["source_file"]).name]
    for node_id in [*row["metadata"]["parent_node_ids"], row["owner_node_id"]]:
        node = nodes[node_id]
        if node["kind"] == "document":
            continue
        label = str(node.get("label") or "").strip()
        title = str(node.get("title") or "").strip()
        value = title if title and title != label else label
        if value:
            parts.append(value[:120])
    return " > ".join(parts)
