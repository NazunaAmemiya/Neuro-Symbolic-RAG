"""Deterministic ownership and contextual source references for both strategies."""

import re

from .models import stable_id


def section_level(block):
    if block.kind.value == "worksheet":
        return 1
    style = re.fullmatch(r"(?:Heading|heading|Tiêu đề)\s*([1-6])", block.style_name or "")
    if style:
        return int(style.group(1))
    text = block.text.strip()
    # Conservative boundaries; uncertain bold paragraphs remain body content.
    if block.kind.value == "paragraph" and block.is_bold and len(text) < 180:
        if re.match(r"^(?:PHẦN|CHƯƠNG|PHỤ LỤC|Mẫu số|MẪU SỐ)\b", text):
            return 1
        if re.match(r"^(?:[IVX]+\.|\d+\.)\s", text):
            return 2
    return None


def build_structure(document, hierarchy=None):
    nodes = {}
    owners = {}
    if hierarchy:
        def visit(node):
            value = node.to_dict()
            value.pop("children")
            nodes[node.node_id] = value
            for key in [node.heading_block_id, *node.body_block_ids]:
                if key:
                    owners[key] = node.node_id
            for child in node.children:
                visit(child)
        visit(hierarchy)
    else:
        root_id = document.document_id
        nodes[root_id] = {"node_id": root_id, "parent_id": None, "kind": "document",
                          "title": document.source_file, "heading_block_id": None, "body_block_ids": []}
        stack = [(0, root_id)]
        for block in document.blocks:
            level = section_level(block)
            if level:
                while len(stack) > 1 and stack[-1][0] >= level:
                    stack.pop()
                node_id = stable_id(document.document_id, "section", block.block_id)
                nodes[node_id] = {"node_id": node_id, "parent_id": stack[-1][1],
                                  "kind": "worksheet" if block.kind.value == "worksheet" else "section",
                                  "title": block.text, "heading_block_id": block.block_id, "body_block_ids": []}
                stack.append((level, node_id))
            else:
                nodes[stack[-1][1]]["body_block_ids"].append(block.block_id)
            owners[block.block_id] = stack[-1][1]
    return nodes, owners


def ancestor_ids(nodes, owner):
    result = []
    parent = nodes[owner]["parent_id"]
    while parent:
        result.insert(0, parent)
        parent = nodes[parent]["parent_id"]
    return result


def structure_metadata(nodes, owner, labels=None):
    """Expose old-project style provision fields without replacing the node tree."""
    kind_to_field = {
        "part": "part", "chapter": "chapter", "section": "section",
        "article": "article", "clause": "clause", "point": "point",
    }
    chain = [*ancestor_ids(nodes, owner), owner]
    result = {}
    for node_id in chain:
        node = nodes[node_id]
        kind = node.get("kind")
        field = kind_to_field.get(kind)
        if not field:
            continue
        label = (labels or {}).get(kind) or node.get("label")
        title = node.get("title") or ""
        result[f"{field}_id"] = node_id
        result[f"{field}_label"] = label
        if field != "point":
            result[f"{field}_title"] = title
    for field in ("part", "chapter", "section", "article", "clause", "point"):
        result.setdefault(f"{field}_id", None)
        result.setdefault(f"{field}_label", None)
        if field != "point":
            result.setdefault(f"{field}_title", None)
    result.setdefault("article_preamble", None)
    result.setdefault("clause_preamble", None)
    return result


def context_ids(blocks, nodes, owners, owned_ids, special):
    block_map = {block.block_id: block for block in blocks}
    owner = owners[owned_ids[0]]
    selected = set()
    # Cross image/table/formula boundaries to reach nearby explanatory paragraphs.
    # The full owner remains available through nodes + ordered_blocks for retrieval expansion.
    if special:
        positions = {block.block_id: index for index, block in enumerate(blocks)}
        for direction, start in [(-1, positions[owned_ids[0]] - 1),
                                 (1, positions[owned_ids[-1]] + 1)]:
            count = 0
            index = start
            while 0 <= index < len(blocks) and count < 2:
                block = blocks[index]
                if owners[block.block_id] != owner:
                    break
                if block.kind.value in {"paragraph", "worksheet"}:
                    selected.add(block.block_id)
                    count += 1
                index += direction
    targets = ancestor_ids(nodes, owner)
    heading = nodes[owner].get("heading_block_id")
    if heading:
        selected.add(heading)
    for key in targets:
        node = nodes[key]
        for block_id in [node.get("heading_block_id"), *node["body_block_ids"]]:
            if block_id and block_map[block_id].kind.value in {"paragraph", "worksheet"}:
                selected.add(block_id)
    return [block.block_id for block in blocks
            if block.block_id in selected and block.block_id not in owned_ids]
