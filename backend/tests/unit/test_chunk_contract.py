from backend.app.ingestion.chunk_contract import finalize_chunks
from backend.app.ingestion.chunker import build_chunks
from backend.app.ingestion.models import BlockKind, DocumentBlock, SourceDocument
from backend.app.ingestion.parser import parse_hierarchy


def test_table_context_and_ownership_preserve_source_order():
    document = SourceDocument("demo", "demo.docx", blocks=[
        DocumentBlock("article", BlockKind.PARAGRAPH, 1, "Điều 1. Phạm vi", "p1"),
        DocumentBlock("clause", BlockKind.PARAGRAPH, 2, "1. Áp dụng như sau", "p2"),
        DocumentBlock("point", BlockKind.PARAGRAPH, 3, "a) Đoạn dẫn", "p3"),
        DocumentBlock("table", BlockKind.TABLE, 4, "Bảng dữ liệu", "t1"),
        DocumentBlock("after", BlockKind.PARAGRAPH, 5, "Giải thích bảng", "p4"),
    ])
    hierarchy, _ = parse_hierarchy(document)
    rows, owners = finalize_chunks(document, build_chunks(document, hierarchy), hierarchy)
    assert [key for row in rows for key in row["block_ids"]] == [
        "article", "clause", "point", "table", "after"
    ]
    table = next(row for row in rows if row["metadata"]["chunk_kind"] == "table")
    assert table["block_ids"] == ["table"]
    assert table["owner_node_id"] == owners["point"] == owners["after"]
    assert owners["clause"] != owners["point"]
    assert table["metadata"]["context_block_ids"] == ["article", "clause", "point", "after"]
    assert "Giải thích bảng" in table["embedding_text"]
    assert table["metadata"]["owned_blocks"][0]["text"] == "Bảng dữ liệu"


def test_long_point_remains_intact():
    text = "a) " + "Nội dung dài. " * 800
    document = SourceDocument("long", "long.docx", lines=["Điều 1. Quy định", text])
    hierarchy, _ = parse_hierarchy(document)
    chunks = build_chunks(document, hierarchy)
    point = next(chunk for chunk in chunks if chunk.level.value == "point")
    assert point.display_text == text
    assert point.block_ids == [document.blocks[1].block_id]


def test_formula_context_crosses_image_and_views_cover_long_text():
    from backend.app.ingestion.chunk_contract import embedding_views

    document = SourceDocument("mixed", "mixed.docx", blocks=[
        DocumentBlock("h", BlockKind.PARAGRAPH, 1, "Điều 1. Áp dụng", "p1"),
        DocumentBlock("f", BlockKind.FORMULA, 2, "x = y", "f1"),
        DocumentBlock("i", BlockKind.IMAGE, 3, "[ảnh]", "i1"),
        DocumentBlock("d", BlockKind.PARAGRAPH, 4, "Trong đó y là ...", "p2"),
    ])
    hierarchy, _ = parse_hierarchy(document)
    rows, _ = finalize_chunks(document, build_chunks(document, hierarchy), hierarchy)
    formula = next(row for row in rows if row["metadata"]["chunk_kind"] == "formula")
    assert formula["metadata"]["context_block_ids"] == ["h", "d"]
    text = "a" * 80000
    views = embedding_views(text, "context" * 1000, "mixed.docx",
                            size=3200, context_characters=800)
    assert "".join(view["text"] for view in views) == text
    assert all(len(view["text"]) <= 3200 and len(view["context"]) <= 800 for view in views)
    assert all(view["text"] == text[view["start"]:view["end"]] for view in views)


def test_form_sections_have_resolvable_parent_nodes():
    from backend.app.ingestion.chunk_structure import build_structure
    from backend.app.ingestion.content_chunker import build_content_chunks
    from backend.app.ingestion.models import SourceRole

    document = SourceDocument("form", "form.docx", source_role=SourceRole.FORM_DOCUMENT, blocks=[
        DocumentBlock("h1", BlockKind.PARAGRAPH, 1, "PHẦN I", "p1", is_bold=True),
        DocumentBlock("h2", BlockKind.PARAGRAPH, 2, "1. Yêu cầu", "p2", is_bold=True),
        DocumentBlock("t", BlockKind.TABLE, 3, "Bảng", "t1"),
    ])
    nodes, owners = build_structure(document)
    child = nodes[owners["t"]]
    assert child["heading_block_id"] == "h2"
    assert nodes[child["parent_id"]]["heading_block_id"] == "h1"
    rows, _ = finalize_chunks(document, build_content_chunks(document))
    assert rows[-1]["metadata"]["context_block_ids"] == ["h1", "h2"]


def test_prepared_loader_preserves_extraction_warnings(tmp_path):
    import json

    from backend.app.ingestion.prepared_loader import load_prepared

    issue = {"code": "embedded_attachment_extracted", "severity": "info",
             "message": "Recursive review pending", "locator": None, "block_id": None}
    (tmp_path / "report.json").write_text(json.dumps({
        "extraction": {"table_count": 7, "issues": [issue]}, "issues": [issue]
    }), encoding="utf-8")
    (tmp_path / "blocks.jsonl").write_text("", encoding="utf-8")
    document = load_prepared(tmp_path, {"artifact_dir": ".", "document_id": "doc",
        "source_file": "doc.docx", "package_id": "pkg", "parent_document_id": "doc",
        "source_role": "primary_legal_document", "source_format": "docx"})
    assert document.report.table_count == 7
    assert document.report.issues[0].to_dict() == issue


def test_audit_rejects_reordered_chunks_and_changed_snapshot(tmp_path):
    import json

    from backend.app.ingestion.chunk_contract import CHUNK_CONFIG, config_hash, snapshot_hash
    from backend.app.ingestion.chunk_structure import build_structure
    from scripts.audit_chunks import audit_chunks

    source = SourceDocument("doc", "fixture.docx", blocks=[
        DocumentBlock("a", BlockKind.PARAGRAPH, 1, "A", "p1"),
        DocumentBlock("f", BlockKind.FORMULA, 2, "x = y", "f1",
                      metadata={"review_status": "unverified"}),
        DocumentBlock("b", BlockKind.PARAGRAPH, 3, "B", "p2"),
    ], package_id="pkg", parent_document_id="doc")
    hierarchy, _ = parse_hierarchy(source)
    chunks, owners = finalize_chunks(source, build_chunks(source, hierarchy), hierarchy)
    prep = tmp_path / "prepared"
    output = tmp_path / "chunks"
    prep.mkdir()
    output.mkdir()

    def write_json(path, value):
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def write_chunks(rows):
        (output / "chunks.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
        )

    block_rows = [block.to_dict() for block in source.blocks]
    (prep / "blocks.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in block_rows), encoding="utf-8"
    )
    write_json(prep / "report.json", {"footnotes": {}, "metadata": {}, "extraction": {}, "issues": []})
    write_json(prep / "manifest.json", [{
        "document_id": "doc", "source_file": "fixture.docx", "artifact_dir": ".",
        "source_role": "primary_legal_document",
        "package_id": "pkg", "parent_document_id": "doc", "source_format": "docx",
    }])
    write_json(output / "manifest.json", [{
        "document_id": "doc", "output_dir": ".", "schema_version": 3,
        "prepared_blocks_sha256": snapshot_hash(prep / "blocks.jsonl"),
        "prepared_report_sha256": snapshot_hash(prep / "report.json"),
        "chunk_config_sha256": config_hash(),
    }])
    write_json(output / "source_units.json", {"ordered_blocks": block_rows, "owners": owners,
               "nodes": build_structure(source, hierarchy)[0], "config": CHUNK_CONFIG})
    write_chunks(chunks)
    passed = audit_chunks(prep, output)
    assert passed["summary"]["failed_documents"] == 0
    assert passed["summary"]["indexing_ready"] is False
    assert passed["summary"]["unreviewed_formula_blocks"] == 1
    original = chunks[0]["display_text"]
    chunks[0]["display_text"] = "CORRUPTED"
    original_embedding = chunks[0]["embedding_text"]
    chunks[0]["embedding_text"] = "CORRUPTED"
    write_chunks(chunks)
    rejected = audit_chunks(prep, output)
    assert "display_text_differs" in rejected["results"][0]["problems"]
    assert "embedding_text_differs" in rejected["results"][0]["problems"]
    chunks[0]["display_text"] = original
    chunks[0]["embedding_text"] = original_embedding
    formula = next(row for row in chunks if row["metadata"]["chunk_kind"] == "formula")
    saved_ids = formula["metadata"]["context_block_ids"]
    saved_text = formula["metadata"]["context_text"]
    formula["metadata"]["context_block_ids"] = []
    formula["metadata"]["context_text"] = ""
    write_chunks(chunks)
    rejected = audit_chunks(prep, output)
    assert "surrounding_context_missing" in rejected["results"][0]["problems"]
    formula["metadata"]["context_block_ids"] = saved_ids
    formula["metadata"]["context_text"] = saved_text
    write_chunks(list(reversed(chunks)))
    rejected = audit_chunks(prep, output)
    assert "source_order_differs" in rejected["results"][0]["problems"]
    write_chunks(chunks)
    with (prep / "blocks.jsonl").open("a", encoding="utf-8") as stream:
        stream.write("\n")
    rejected = audit_chunks(prep, output)
    assert "prepared_snapshot_changed" in rejected["results"][0]["problems"]
    write_json(prep / "report.json", {"footnotes": {"1": "changed"}})
    rejected = audit_chunks(prep, output)
    assert "prepared_report_changed" in rejected["results"][0]["problems"]
