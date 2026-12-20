"""Build a scoped graph without turning every chunk into a graph node."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def build_graph(chunks_dir: Path, config: dict) -> dict:
    manifest = _read(chunks_dir / "manifest.json")
    package = config["package_id"]
    attachments = set(config["attachment_files"])
    package_entries = [row for row in manifest if row["package_id"] == package]
    primaries = [row for row in package_entries if row["source_role"] == "primary_legal_document"]
    if len(primaries) != 1:
        raise ValueError(f"Expected one primary source in {package}, got {len(primaries)}")
    primary = primaries[0]
    actual = {row["source_file"]: row for row in package_entries if row is not primary}
    if unknown := attachments - actual.keys():
        raise ValueError(f"Attachment files absent from package: {sorted(unknown)}")
    selected = [primary, *(actual[path] for path in sorted(attachments))]
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    root_ids: dict[str, str] = {}
    for entry in selected:
        units = _read(chunks_dir / entry["output_dir"] / "source_units.json")
        source_nodes = units["nodes"]
        roots = [node for node in source_nodes.values() if node["parent_id"] is None]
        if len(roots) != 1:
            raise ValueError(f"Expected one root: {entry['source_file']}")
        root_ids[entry["source_file"]] = roots[0]["node_id"]
        for node_id, node in source_nodes.items():
            if node_id != node["node_id"] or node_id in nodes:
                raise ValueError(f"Invalid or duplicate node ID: {node_id}")
            nodes[node_id] = {
                "id": node_id,
                "kind": "document" if entry is primary and node_id == roots[0]["node_id"]
                else "attachment_file" if node_id == roots[0]["node_id"]
                else node["kind"],
                "label": node.get("label") or "",
                "title": node.get("title") or "",
                "package_id": package,
                "source_file": entry["source_file"],
                "source_role": entry["source_role"],
                "parent_id": node["parent_id"],
            }
            if node["parent_id"]:
                if node["parent_id"] not in source_nodes:
                    raise ValueError(f"Orphan node: {node_id}")
                edges.append({"from": node["parent_id"], "to": node_id,
                              "type": "CONTAINS", "basis": "source_structure"})
        # Validate evidence references without storing chunk text in Neo4j.
        chunk_ids = set()
        with (chunks_dir / entry["output_dir"] / "chunks.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                chunk = json.loads(line)
                if chunk["owner_node_id"] not in source_nodes or chunk["chunk_id"] in chunk_ids:
                    raise ValueError(f"Invalid chunk ownership: {entry['source_file']}")
                chunk_ids.add(chunk["chunk_id"])
        if len(chunk_ids) != entry["chunk_count"]:
            raise ValueError(f"Chunk count mismatch: {entry['source_file']}")
    primary_root = root_ids[primary["source_file"]]
    for attachment in selected[1:]:
        edges.append({"from": root_ids[attachment["source_file"]], "to": primary_root,
                      "type": "ATTACHED_TO", "basis": "source_catalog"})
    source_hash = sha256((chunks_dir / "manifest.json").read_bytes()).hexdigest()
    return {"schema_version": 1, "package_id": package, "manifest_sha256": source_hash,
            "source_files": [entry["source_file"] for entry in selected],
            "nodes": sorted(nodes.values(), key=lambda row: row["id"]),
            "edges": sorted(edges, key=lambda row: (row["type"], row["from"], row["to"]))}
