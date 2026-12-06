from .models import BlockKind, LegalChunk, LegalNode, SourceDocument, stable_id


def build_chunks(document: SourceDocument, root: LegalNode) -> list[LegalChunk]:
    """Own each heading at its node and emit contiguous runs in source order."""
    chunks = []
    blocks = document.block_map()

    def visit(node, ancestors, labels):
        labels = dict(labels)
        labels[node.kind.value] = node.label
        owned_ids = [*([node.heading_block_id] if node.heading_block_id else []),
                     *node.body_block_ids]
        owned = sorted((blocks[key] for key in owned_ids), key=lambda block: block.order)
        groups = []
        for block in owned:
            special = block.kind in {BlockKind.TABLE, BlockKind.FORMULA}
            if (not groups or special or groups[-1][-1].kind in {BlockKind.TABLE, BlockKind.FORMULA}
                    or block.order != groups[-1][-1].order + 1):
                groups.append([])
            groups[-1].append(block)
        for group in groups:
            kind = group[0].kind.value if group[0].kind in {BlockKind.TABLE, BlockKind.FORMULA} else "text"
            text = "\n".join(block.text for block in group if block.text)
            context = "\n".join(f"{parent.kind.value} {parent.label}: {parent.title}" for parent in ancestors)
            chunks.append(LegalChunk(
                chunk_id=stable_id(document.document_id, node.node_id, *[b.block_id for b in group]),
                document_id=document.document_id, node_id=node.node_id, level=node.kind,
                scope=node.scope, labels=labels, display_text=text,
                embedding_text="\n".join(value for value in [context, text] if value),
                parent_ids=[parent.node_id for parent in ancestors],
                block_ids=[b.block_id for b in group],
                asset_ids=list(dict.fromkeys(asset for b in group for asset in b.asset_ids)),
                source_file=document.source_file, source_start_order=group[0].order,
                source_end_order=group[-1].order,
                metadata={"chunk_kind": kind, "owner_node_id": node.node_id},
            ))
        for child in node.children:
            visit(child, [*ancestors, node], labels)

    visit(root, [], {})
    return sorted(chunks, key=lambda chunk: chunk.source_start_order)
