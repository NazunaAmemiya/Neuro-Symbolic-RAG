import pytest

from backend.app.graph.expansion import context_chunks, expand_anchors


def test_context_chunks_take_nearest_parent_without_repeating_direct_evidence():
    rows = {
        "direct": {"chunk_id": "direct", "owner_node_id": "leaf",
                   "source_file": "pkg/form.doc", "display_text": "direct"},
        "parent": {"chunk_id": "parent", "owner_node_id": "parent",
                   "source_file": "pkg/form.doc", "display_text": "parent context"},
        "wrong_file": {"chunk_id": "wrong_file", "owner_node_id": "root",
                       "source_file": "pkg/other.doc", "display_text": "wrong"},
    }
    expansion = {"scopes": [{"chunk_id": "direct", "root_source_file": "pkg/form.doc",
                             "path": [{"id": "root"}, {"id": "parent"}, {"id": "leaf"}]}]}
    result = context_chunks(expansion, rows, {"direct"})
    assert [row["chunk_id"] for row in result] == ["parent"]
    assert result[0]["via_anchor_chunk_id"] == "direct"


def test_expansion_rejects_unbounded_depth():
    with pytest.raises(ValueError, match="bounds"):
        expand_anchors(None, [], "pkg", max_depth=100)


def test_expansion_does_not_accept_an_anchor_without_a_root_path():
    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def run(self, *_args, **_kwargs):
            return [{"chunk_id": "c", "root_id": None, "path": None}]

    class Driver:
        def session(self, **_):
            return Session()

    anchor = {"chunk_id": "c", "owner_node_id": "n", "source_file": "doc"}
    result = expand_anchors(Driver(), [anchor], "pkg", max_depth=0)
    assert result["scopes"] == []
    assert result["unmatched_chunk_ids"] == ["c"]
