"""Common serialized chunk contract, source rendering, and embedding views."""

import json
from hashlib import sha256

from .chunk_context import breadcrumb
from .chunk_metadata import document_admin
from .chunk_rendering import display_text, embedding_text, embedding_views
from .chunk_structure import ancestor_ids, build_structure, context_ids, structure_metadata

CHUNK_CONFIG = {
    "version": 4,
    "context_policy": "source_leaf_plus_breadcrumb_and_nearest_two_paragraphs_each_side",
    "embedding_view_characters": 3200,
    "embedding_context_characters": 800,
    "form_window_characters": 4000,
    "token_budget": None,
}


def snapshot_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def config_hash():
    return sha256(json.dumps(CHUNK_CONFIG, sort_keys=True).encode()).hexdigest()


def finalize_chunks(document, chunks, hierarchy=None, validity_registry=None):
    blocks = document.block_map()
    nodes, owners = build_structure(document, hierarchy)
    rows = []
    for chunk in chunks:
        row = chunk.to_dict()
        metadata = row["metadata"]
        owned = [blocks[key] for key in row["block_ids"]]
        owner = owners[owned[0].block_id]
        if any(owners[block.block_id] != owner for block in owned):
            raise ValueError("Chunk crosses ownership boundary")
        kind = metadata.get("chunk_kind", metadata.get("content_kind"))
        contexts = context_ids(document.blocks, nodes, owners, row["block_ids"],
                               kind in {"table", "formula", "worksheet_rows"})
        context = "\n".join(blocks[key].text for key in contexts)
        payload = [block.to_dict() for block in owned]
        text = display_text(payload)
        path = breadcrumb(row, nodes, owner)
        structure = structure_metadata(nodes, owner, row.get("labels"))
        admin = document_admin(document.package_id, validity_registry or {})
        metadata.update({
            "schema_version": 3, "owner_node_id": owner,
            "owned_blocks": payload, "context_block_ids": contexts,
            "context_text": context, "parent_node_ids": ancestor_ids(nodes, owner),
            "footnotes": {key: document.footnotes[key] for block in owned
                          for key in block.footnote_ids if key in document.footnotes},
            "context_policy": CHUNK_CONFIG["context_policy"],
            "breadcrumb": path,
            "admin": admin,
            "embedding_views": embedding_views(
                text, context, path,
                size=CHUNK_CONFIG["embedding_view_characters"],
                context_characters=CHUNK_CONFIG["embedding_context_characters"],
            ),
            "size_policy": "canonical_unit_preserved; character_views_require_model_token_check",
        })
        row.update(package_id=document.package_id, parent_document_id=document.parent_document_id,
                   source_role=document.source_role.value, owner_node_id=owner, schema_version=3,
                   display_text=text, embedding_text=embedding_text(document.source_file, text, context, path),
                   admin=admin, structure=structure)
        rows.append(row)
    return rows, owners
