"""Render source blocks separately from contextual embedding representations."""

from __future__ import annotations


def display_text(blocks: list[dict]) -> str:
    rendered = []
    for block in blocks:
        text = block["text"]
        formulas = []
        for cell in block.get("metadata", {}).get("cells", []):
            if cell.get("formula"):
                cached = cell.get("cached_value")
                suffix = f"; kết quả lưu sẵn: {cached}" if cached is not None else ""
                formulas.append(f"{cell.get('coordinate')}: {cell['formula']}{suffix}")
        if formulas:
            text = "\n".join([text, "[BIỂU THỨC EXCEL]", *formulas])
        if text:
            rendered.append(text)
    return "\n".join(rendered)


def embedding_text(source: str, text: str, context: str, breadcrumb: str = "") -> str:
    """Build a searchable view while keeping canonical citation text independent."""
    return "\n".join(value for value in [source, breadcrumb, context, text] if value)


def embedding_views(text: str, context: str, breadcrumb: str, *, size: int,
                    context_characters: int) -> list[dict]:
    prefix = context[:context_characters]
    path = breadcrumb
    return [
        {"start": start, "end": min(start + size, len(text)),
         "text": text[start:start + size], "context": prefix, "breadcrumb": path}
        for start in range(0, len(text), size)
    ]
