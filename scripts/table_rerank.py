"""Find an unambiguous Word table using its stored rows and columns."""

import re

from scripts.query_routing import fold
from scripts.baseline_source import iter_document_rows


def _phrase_present(phrase: str, question: str) -> bool:
    value = re.sub(r"\s+", " ", fold(phrase)).strip()
    return len(value) >= 4 and bool(re.search(rf"(?<!\w){re.escape(value)}(?!\w)", question))


def table_match_score(question: str, chunk: dict) -> int:
    """Require a named data row and column in the same structured table."""
    text = re.sub(r"\s+", " ", fold(question))
    if not re.search(r"\bbang\b", text):
        return 0
    best = 0
    for block in chunk.get("metadata", {}).get("owned_blocks", []):
        table = block.get("table")
        if not table:
            continue
        cells = table.get("cells", [])
        if not cells:
            continue
        first_row = min(cell["row"] for cell in cells)
        headers = [cell for cell in cells if cell["row"] == first_row]
        header_columns = {cell["column"] for cell in headers
                          if _phrase_present(cell.get("text", ""), text)}
        for row_number in {cell["row"] for cell in cells if cell["row"] != first_row}:
            row = [cell for cell in cells if cell["row"] == row_number]
            label_cells = [cell for cell in row
                           if _phrase_present(cell.get("text", ""), text)]
            if not label_cells:
                continue
            label_columns = {cell["column"] for cell in label_cells}
            score = 1 + len(header_columns) if header_columns - label_columns else 1
            best = max(best, score)
    return best


def unique_table_chunk(question: str, chunks_root, entries: list[dict],
                       source_file: str | None) -> str | None:
    """Search the whole selected file, independent of the vector candidate pool.

    A match requires a named data row and a different named column in one table.
    Ambiguous matches leave retrieval unchanged.
    """
    if not source_file or not re.search(r"\bbang\b", fold(question)):
        return None
    candidates = []
    for entry in entries:
        if entry["source_file"] != source_file:
            continue
        for row, _ in iter_document_rows(chunks_root, entry):
            score = table_match_score(question, row)
            if score >= 2:
                candidates.append((score, row["chunk_id"]))
    if not candidates:
        return None
    best = max(score for score, _ in candidates)
    winners = [chunk_id for score, chunk_id in candidates if score == best]
    return winners[0] if len(winners) == 1 else None
