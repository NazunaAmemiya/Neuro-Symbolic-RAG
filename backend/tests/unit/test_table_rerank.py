from scripts.table_rerank import table_match_score, unique_table_chunk


def _chunk(cells):
    return {"metadata": {"owned_blocks": [{"table": {"cells": [
        {"row": row, "column": column, "text": text}
        for row, column, text in cells
    ]}}]}}


def test_named_row_and_header_in_same_table():
    target = _chunk([(0, 0, "Danh mục hàng hóa"), (0, 1, "Mã HS"),
                     (1, 0, "Hàng hóa B"), (1, 1, "9030")])
    distractor = _chunk([(0, 0, "Danh mục hàng hóa"), (0, 1, "Xuất xứ"),
                         (1, 0, "Hàng hóa B"), (1, 1, "Việt Nam")])
    question = "Trong bảng ví dụ, Hàng hóa B có mã HS nào?"
    assert table_match_score(question, target) == 2
    assert table_match_score(question, distractor) == 1
    assert table_match_score("Hàng hóa B có mã HS nào?", target) == 0


def test_full_source_lookup_requires_unique_row_and_column(monkeypatch):
    target = _chunk([(0, 0, "Danh mục hàng hóa"), (0, 1, "Mã HS"),
                     (1, 0, "Hàng hóa B"), (1, 1, "9030")])
    target["chunk_id"] = "target"
    distractor = _chunk([(0, 0, "Danh mục hàng hóa"), (0, 1, "Xuất xứ"),
                         (1, 0, "Hàng hóa B"), (1, 1, "Việt Nam")])
    distractor["chunk_id"] = "distractor"
    rows = [distractor, target]
    monkeypatch.setattr("scripts.table_rerank.iter_document_rows",
                        lambda *_: ((row, {}) for row in rows))
    entries = [{"source_file": "form.docx"}]
    question = "Trong bảng, Hàng hóa B có mã HS nào?"
    assert unique_table_chunk(question, None, entries, "form.docx") == "target"
    rows.append({**target, "chunk_id": "second_match"})
    assert unique_table_chunk(question, None, entries, "form.docx") is None


def test_extra_named_column_breaks_table_tie(monkeypatch):
    catalog = _chunk([(0, 0, "Danh mục hàng hóa"), (0, 1, "Mã HS"),
                      (1, 0, "Hàng hóa A"), (1, 1, "9025")])
    lots = _chunk([(0, 0, "Phạm vi cung cấp"), (0, 1, "Mã HS"),
                   (1, 0, "Hàng hóa A"), (1, 1, "9025")])
    catalog["chunk_id"] = "catalog"
    lots["chunk_id"] = "lots"
    monkeypatch.setattr("scripts.table_rerank.iter_document_rows",
                        lambda *_: ((row, {}) for row in [lots, catalog]))
    question = "Trong bảng danh mục hàng hóa, Hàng hóa A có mã HS nào?"
    assert unique_table_chunk(question, None, [{"source_file": "form.docx"}],
                              "form.docx") == "catalog"
