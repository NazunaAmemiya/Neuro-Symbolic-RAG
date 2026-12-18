"""Build contextual paths for chunk citations and embedding views."""


def breadcrumb(row, nodes, owner):
    """Return a readable source path from the file through its owning node."""
    parts = [row.get("source_file", "")]
    for node_id in [*row.get("parent_ids", []), owner]:
        node = nodes[node_id]
        if node.get("kind") == "document":
            continue
        label = str(node.get("label") or "").strip()
        title = str(node.get("title") or "").strip()
        value = title if title and title != label else label
        if value:
            parts.append(value[:160])
    return " > ".join(part for part in parts if part)
