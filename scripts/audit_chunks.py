"""Audit generated chunks against preparation artifacts block by block."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.ingestion.chunk_contract import (
    CHUNK_CONFIG,
    config_hash,
    display_text,
    embedding_text,
    embedding_views,
)
from backend.app.ingestion.chunk_context import breadcrumb
from backend.app.ingestion.chunk_structure import ancestor_ids, build_structure
from backend.app.ingestion.chunk_structure import context_ids as expected_context_ids
from backend.app.ingestion.parser import parse_hierarchy
from backend.app.ingestion.prepared_loader import load_prepared


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preparation-dir", type=Path, default=Path("data/artifacts"))
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument(
        "--output", type=Path, default=Path("data/derived/audits/chunks/chunk_audit.json")
    )
    args = parser.parse_args()
    report = audit_chunks(args.preparation_dir, args.chunks_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    if report["summary"]["failed_documents"]:
        raise SystemExit(1)


def audit_chunks(preparation_dir: Path, chunks_dir: Path) -> dict[str, Any]:
    preparation = _load_json(preparation_dir / "manifest.json")
    chunk_manifest = _load_json(chunks_dir / "manifest.json")
    if not isinstance(preparation, list) or not isinstance(chunk_manifest, list):
        raise TypeError("Preparation and chunk manifests must be arrays")
    chunk_by_document = {row["document_id"]: row for row in chunk_manifest}
    results = []
    for source in preparation:
        document_id = source["document_id"]
        problems: list[str] = []
        chunk_entry = chunk_by_document.get(document_id)
        if chunk_entry is None:
            results.append({"source": source["source_file"], "problems": ["missing_chunks"]})
            continue
        blocks = _load_jsonl(preparation_dir / source["artifact_dir"] / "blocks.jsonl")
        chunks = _load_jsonl(chunks_dir / chunk_entry["output_dir"] / "chunks.jsonl")
        if len({chunk["chunk_id"] for chunk in chunks}) != len(chunks):
            problems.append("duplicate_chunk_ids")
        block_map = {block["block_id"]: block for block in blocks}
        references = Counter(
            block_id for chunk in chunks for block_id in chunk.get("block_ids", [])
        )
        if chunk_entry.get("schema_version") != 3:
            problems.append("unsupported_chunk_schema")
        if chunk_entry.get("schema_version") in {2, 3}:
            source_path = preparation_dir / source["artifact_dir"] / "blocks.jsonl"
            if sha256(source_path.read_bytes()).hexdigest() != chunk_entry.get("prepared_blocks_sha256"):
                problems.append("prepared_snapshot_changed")
            flattened = [key for chunk in chunks for key in chunk["block_ids"]]
            if flattened != [block["block_id"] for block in blocks]:
                problems.append("source_order_differs")
            units = _load_json(chunks_dir / chunk_entry["output_dir"] / "source_units.json")
            if chunk_entry.get("schema_version") == 3:
                report_path = preparation_dir / source["artifact_dir"] / "report.json"
                if sha256(report_path.read_bytes()).hexdigest() != chunk_entry.get("prepared_report_sha256"):
                    problems.append("prepared_report_changed")
                if chunk_entry.get("chunk_config_sha256") != config_hash() or units.get("config") != CHUNK_CONFIG:
                    problems.append("chunk_config_changed")
                document = load_prepared(preparation_dir, source)
                hierarchy = parse_hierarchy(document)[0] if source["source_role"] == "primary_legal_document" else None
                expected_nodes, expected_owners = build_structure(document, hierarchy)
                if units.get("nodes") != expected_nodes or units.get("owners") != expected_owners:
                    problems.append("source_structure_differs")
            if units.get("ordered_blocks") != blocks:
                problems.append("canonical_source_differs")
            positions = {block["block_id"]: index for index, block in enumerate(blocks)}
            for chunk in chunks:
                metadata = chunk.get("metadata", {})
                owned = metadata.get("owned_blocks", [])
                expected = [block_map[key] for key in chunk["block_ids"] if key in block_map]
                if owned != expected:
                    problems.append("owned_payload_differs")
                if chunk_entry.get("schema_version") == 3 and expected:
                    canonical_text = display_text(expected)
                    contexts = metadata.get("context_block_ids", [])
                    context_value = "\n".join(block_map[key]["text"] for key in contexts if key in block_map)
                    owner = expected_owners[expected[0]["block_id"]]
                    expected_path = breadcrumb(chunk, expected_nodes, owner)
                    if chunk.get("display_text") != canonical_text:
                        problems.append("display_text_differs")
                    if chunk.get("embedding_text") != embedding_text(source["source_file"], canonical_text, context_value, expected_path):
                        problems.append("embedding_text_differs")
                    if metadata.get("embedding_views") != embedding_views(
                        canonical_text, context_value, expected_path,
                        size=CHUNK_CONFIG["embedding_view_characters"],
                        context_characters=CHUNK_CONFIG["embedding_context_characters"],
                    ):
                        problems.append("embedding_views_differ")
                    special = _chunk_kind(chunk) in {"table", "formula", "worksheet_rows"}
                    required = expected_context_ids(document.blocks, expected_nodes, expected_owners,
                                                    chunk["block_ids"], special)
                    if contexts != required:
                        problems.append("surrounding_context_missing")
                    if metadata.get("owner_node_id") != owner or chunk.get("owner_node_id") != owner:
                        problems.append("owner_mismatch")
                    if metadata.get("breadcrumb") != expected_path:
                        problems.append("breadcrumb_differs")
                    if metadata.get("parent_node_ids") != ancestor_ids(expected_nodes, owner):
                        problems.append("ancestor_links_differ")
                    notes = {key: document.footnotes[key] for block in expected
                             for key in block.get("footnote_ids", []) if key in document.footnotes}
                    if metadata.get("footnotes") != notes:
                        problems.append("footnotes_differ")
                if any(units["owners"].get(key) != chunk.get("owner_node_id") for key in chunk["block_ids"]):
                    problems.append("owner_mismatch")
                context_ids = metadata.get("context_block_ids", [])
                if any(key not in block_map for key in context_ids):
                    problems.append("unknown_context")
                elif metadata.get("context_text") != "\n".join(block_map[key]["text"] for key in context_ids):
                    problems.append("context_text_differs")
                if chunk_entry.get("schema_version") == 2 and _chunk_kind(chunk) in {"table", "formula", "worksheet_rows"} and expected:
                    required_context = set()
                    for direction, start in [(-1, positions[expected[0]["block_id"]] - 1),
                                             (1, positions[expected[-1]["block_id"]] + 1)]:
                        index = start
                        while 0 <= index < len(blocks):
                            candidate = blocks[index]
                            if (units["owners"].get(candidate["block_id"]) != chunk.get("owner_node_id")
                                    or candidate["kind"] not in {"paragraph", "worksheet"}):
                                break
                            required_context.add(candidate["block_id"])
                            index += direction
                    if not required_context.issubset(set(context_ids)):
                        problems.append("surrounding_context_missing")
        missing = sorted(set(block_map) - set(references))
        duplicate = sorted(block_id for block_id, count in references.items() if count != 1)
        extra = sorted(set(references) - set(block_map))
        if missing:
            problems.append(f"missing_blocks:{len(missing)}")
        if duplicate:
            problems.append(f"nonunique_block_references:{len(duplicate)}")
        if extra:
            problems.append(f"unknown_blocks:{len(extra)}")

        expected_assets = {
            asset_id for block in blocks for asset_id in block.get("asset_ids", [])
        }
        chunk_assets = {asset_id for chunk in chunks for asset_id in chunk.get("asset_ids", [])}
        if expected_assets != chunk_assets:
            problems.append(
                f"asset_coverage:missing_{len(expected_assets - chunk_assets)}:extra_{len(chunk_assets - expected_assets)}"
            )

        table_blocks = [block for block in blocks if block["kind"] == "table"]
        formula_blocks = [block for block in blocks if block["kind"] == "formula"]
        formula_cells = 0
        cached_formula_values = 0
        reviewed_formula_blocks = 0
        unreviewed_formula_blocks = 0
        table_failures = 0
        formula_failures = 0
        for block in table_blocks:
            matches = [chunk for chunk in chunks if block["block_id"] in chunk.get("block_ids", [])]
            if len(matches) != 1 or _chunk_kind(matches[0]) not in {"table", "worksheet_rows"}:
                table_failures += 1
                continue
            if block.get("text") and block["text"] not in matches[0].get("display_text", ""):
                table_failures += 1
            copied = _chunk_block_payload(matches[0], block["block_id"])
            if block.get("table") is not None:
                actual_table = matches[0].get("metadata", {}).get("table")
                if actual_table is None and copied:
                    actual_table = copied.get("table")
                if actual_table != block["table"]:
                    table_failures += 1
            cells = block.get("metadata", {}).get("cells", [])
            source_formulas = {
                cell["coordinate"]: {
                    "formula": cell["formula"],
                    "cached_value": cell.get("cached_value"),
                }
                for cell in cells
                if isinstance(cell, dict) and cell.get("formula")
            }
            formula_cells += len(source_formulas)
            cached_formula_values += sum(
                value["cached_value"] is not None for value in source_formulas.values()
            )
            if source_formulas:
                copied_cells = (copied or {}).get("metadata", {}).get("cells", [])
                copied_formulas = {
                    cell["coordinate"]: {
                        "formula": cell["formula"],
                        "cached_value": cell.get("cached_value"),
                    }
                    for cell in copied_cells
                    if isinstance(cell, dict) and cell.get("formula")
                }
                if copied_formulas != source_formulas:
                    formula_failures += 1
                if not all(
                    formula in matches[0].get("display_text", "")
                    for formula in (value["formula"] for value in source_formulas.values())
                ):
                    formula_failures += 1

        for block in formula_blocks:
            if block.get("metadata", {}).get("review_status") == "reviewed_visual":
                reviewed_formula_blocks += 1
            else:
                unreviewed_formula_blocks += 1
            matches = [chunk for chunk in chunks if block["block_id"] in chunk.get("block_ids", [])]
            if len(matches) != 1 or _chunk_kind(matches[0]) != "formula":
                formula_failures += 1
                continue
            if block.get("text") and block["text"] not in matches[0].get("display_text", ""):
                formula_failures += 1
            actual = _chunk_formula_payload(matches[0], block["block_id"])
            expected = block.get("metadata", {})
            if not isinstance(actual, dict) or not _same_formula_payload(actual, expected):
                formula_failures += 1
        if table_failures:
            problems.append(f"table_failures:{table_failures}")
        if formula_failures:
            problems.append(f"formula_failures:{formula_failures}")

        if source["source_role"] != "primary_legal_document":
            for chunk in chunks:
                if (
                    chunk.get("source_role") != source["source_role"]
                    or chunk.get("package_id") != source["package_id"]
                    or chunk.get("parent_document_id") != source["parent_document_id"]
                ):
                    problems.append("form_or_appendix_linkage_mismatch")
                    break
        results.append(
            {
                "source": source["source_file"],
                "source_role": source["source_role"],
                "blocks": len(blocks),
                "chunks": len(chunks),
                "tables": len(table_blocks),
                "formula_blocks": len(formula_blocks),
                "reviewed_formula_blocks": reviewed_formula_blocks,
                "unreviewed_formula_blocks": unreviewed_formula_blocks,
                "formula_cells": formula_cells,
                "cached_formula_values": cached_formula_values,
                "assets": len(expected_assets),
                "problems": problems,
            }
        )

    manifest_extras = sorted(set(chunk_by_document) - {row["document_id"] for row in preparation})
    summary = {
        "source_documents": len(preparation),
        "chunked_documents": len(chunk_manifest),
        "chunks": sum(row.get("chunks", 0) for row in results),
        "source_blocks": sum(row.get("blocks", 0) for row in results),
        "table_blocks": sum(row.get("tables", 0) for row in results),
        "formula_blocks": sum(row.get("formula_blocks", 0) for row in results),
        "reviewed_formula_blocks": sum(
            row.get("reviewed_formula_blocks", 0) for row in results
        ),
        "unreviewed_formula_blocks": sum(
            row.get("unreviewed_formula_blocks", 0) for row in results
        ),
        "xlsx_formula_cells": sum(row.get("formula_cells", 0) for row in results),
        "xlsx_cached_formula_values": sum(
            row.get("cached_formula_values", 0) for row in results
        ),
        "linked_assets": sum(row.get("assets", 0) for row in results),
        "failed_documents": sum(bool(row["problems"]) for row in results)
        + int(bool(manifest_extras)),
        "extra_chunk_manifest_documents": manifest_extras,
        "scope": "exact block/table/formula/form-link coverage; not semantic legal validation",
        "indexing_ready": False,
        "indexing_notice": "Requires human source approval and an embedding-model token budget; preservation PASS alone is insufficient.",
    }
    return {"summary": summary, "results": results}


def _chunk_kind(chunk: dict[str, Any]) -> str | None:
    metadata = chunk.get("metadata", {})
    return metadata.get("chunk_kind") or metadata.get("content_kind")


def _chunk_block_payload(chunk: dict[str, Any], block_id: str) -> dict[str, Any] | None:
    metadata = chunk.get("metadata", {})
    for block in metadata.get("owned_blocks", metadata.get("blocks", [])):
        if block.get("block_id") == block_id:
            return block
    return None


def _chunk_formula_payload(chunk: dict[str, Any], block_id: str) -> dict[str, Any] | None:
    """Read formula metadata from either chunk strategy's serialized shape."""

    direct = chunk.get("metadata", {}).get("formula")
    if isinstance(direct, dict):
        return direct
    block = _chunk_block_payload(chunk, block_id)
    payload = (block or {}).get("metadata")
    return payload if isinstance(payload, dict) else None


def _same_formula_payload(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    """Compare source transcription fields while allowing chunk-level review enrichment."""

    # The chunker may add a reviewed transcription to its formula metadata. Every field
    # already present in the prepared source block must remain unchanged.
    return all(actual.get(key) == value for key, value in expected.items())


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


if __name__ == "__main__":
    main()
