"""Bounded structural traversal from retrieved chunk owners."""

from __future__ import annotations

import json
from pathlib import Path


def source_rows(chunks_dir: Path, source_files: set[str]) -> dict[str, dict]:
    manifest = json.loads((chunks_dir / "manifest.json").read_text(encoding="utf-8"))
    rows = {}
    for entry in manifest:
        if entry["source_file"] not in source_files:
            continue
        with (chunks_dir / entry["output_dir"] / "chunks.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if row["chunk_id"] in rows:
                    raise ValueError(f"Duplicate chunk ID: {row['chunk_id']}")
                rows[row["chunk_id"]] = row
    return rows


def expand_anchors(driver, anchors: list[dict], package_id: str, *, max_anchors: int = 5,
                   max_depth: int = 6) -> dict:
    """Return descriptors only; source text remains in canonical local chunks."""
    if not 0 <= max_depth <= 6 or not 1 <= max_anchors <= 20:
        raise ValueError("Graph traversal bounds are outside the supported range")
    unique = []
    seen = set()
    for anchor in anchors:
        owner = anchor["owner_node_id"]
        if owner not in seen:
            unique.append(anchor)
            seen.add(owner)
        if len(unique) >= max_anchors:
            break
    if not unique:
        return {"anchors": [], "scopes": [], "unmatched_chunk_ids": []}
    with driver.session(database="neo4j") as session:
        records = [dict(record) for record in session.run("""
            UNWIND $anchors AS anchor
            MATCH (n:KgNode {id: anchor.owner_node_id, package_id: $package})
            WHERE n.source_file = anchor.source_file
            OPTIONAL MATCH path = (root:KgNode)-[:CONTAINS*0..6]->(n)
            WHERE root.kind IN ['document', 'attachment_file']
              AND length(path) <= $max_depth
            WITH anchor, n, root, path ORDER BY length(path) DESC
            WITH anchor, n, head(collect(root)) AS root, head(collect(path)) AS path
            OPTIONAL MATCH (root)-[:ATTACHED_TO]->(legal:KgNode)
            RETURN anchor.chunk_id AS chunk_id, n.id AS owner_id,
                   n.kind AS owner_kind, n.title AS owner_title,
                   [node IN nodes(path) | {id: node.id, kind: node.kind,
                                            title: node.title, label: node.label}] AS path,
                   root.id AS root_id, root.source_file AS root_source_file,
                   legal.id AS linked_document_id,
                   legal.source_file AS linked_document_file
        """, anchors=unique, package=package_id, max_depth=max_depth)]
    scopes = [record for record in records if record["root_id"] is not None]
    matched = {record["chunk_id"] for record in scopes}
    return {"anchors": unique, "scopes": scopes,
            "unmatched_chunk_ids": [anchor["chunk_id"] for anchor in unique
                                    if anchor["chunk_id"] not in matched]}


def context_chunks(expansion: dict, rows: dict[str, dict], direct_ids: set[str],
                   *, limit: int = 3) -> list[dict]:
    """Read a few ancestor-owned chunks without inventing a legal relation."""
    if limit < 0 or limit > 20:
        raise ValueError("Context limit is outside the supported range")
    if limit == 0:
        return []
    by_owner: dict[str, list[dict]] = {}
    for row in rows.values():
        by_owner.setdefault(row["owner_node_id"], []).append(row)
    selected = []
    seen = set(direct_ids)
    for scope in expansion["scopes"]:
        # The path is root → anchor. Prefer the nearest parent, then its parent.
        for node in reversed((scope.get("path") or [])[:-1]):
            for row in by_owner.get(node["id"], []):
                if (row["chunk_id"] in seen
                        or row["source_file"] != scope["root_source_file"]
                        or not row["display_text"].strip()):
                    continue
                selected.append({"chunk_id": row["chunk_id"],
                                 "source_file": row["source_file"],
                                 "owner_node_id": row["owner_node_id"],
                                 "via_anchor_chunk_id": scope["chunk_id"],
                                 "excerpt": " ".join(row["display_text"].split())[:700]})
                seen.add(row["chunk_id"])
                break
            if len(selected) >= limit:
                return selected
    return selected
