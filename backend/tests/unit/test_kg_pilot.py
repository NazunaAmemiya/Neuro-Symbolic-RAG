import json

import pytest

from backend.app.graph.pilot import build_graph


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_graph_uses_source_hierarchy_and_rejects_unknown_attachment(tmp_path):
    entries = [
        {"package_id": "pkg", "source_role": "primary_legal_document",
         "source_file": "pkg/law.docx", "output_dir": "law", "chunk_count": 1},
        {"package_id": "pkg", "source_role": "form_document",
         "source_file": "pkg/form.doc", "output_dir": "form", "chunk_count": 1},
    ]
    _write(tmp_path / "manifest.json", entries)
    _write(tmp_path / "law/source_units.json", {"nodes": {
        "doc": {"node_id": "doc", "kind": "document", "parent_id": None},
        "article": {"node_id": "article", "kind": "article", "parent_id": "doc", "label": "1"},
    }})
    _write(tmp_path / "form/source_units.json", {"nodes": {
        "form": {"node_id": "form", "kind": "document", "parent_id": None},
    }})
    (tmp_path / "law/chunks.jsonl").write_text(
        json.dumps({"chunk_id": "c1", "owner_node_id": "article"}) + "\n", encoding="utf-8")
    (tmp_path / "form/chunks.jsonl").write_text(
        json.dumps({"chunk_id": "c2", "owner_node_id": "form"}) + "\n", encoding="utf-8")
    config = {"package_id": "pkg", "attachment_files": ["pkg/form.doc"]}
    graph = build_graph(tmp_path, config)
    assert len(graph["nodes"]) == 3
    assert {(edge["from"], edge["to"], edge["type"]) for edge in graph["edges"]} == {
        ("doc", "article", "CONTAINS"), ("form", "doc", "ATTACHED_TO")}
    with pytest.raises(ValueError, match="absent"):
        build_graph(tmp_path, {"package_id": "pkg", "attachment_files": ["pkg/other.doc"]})
