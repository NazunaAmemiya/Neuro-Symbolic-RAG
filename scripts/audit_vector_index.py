"""Compare a local Qdrant index with the chunk embedding-input inventory."""

from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path

from qdrant_client import QdrantClient, models


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-dir", type=Path, default=Path("data/runtime/full_corpus"))
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument("--input-audit", type=Path,
                        default=Path("data/derived/baseline/embedding_input_audit.json"))
    parser.add_argument("--output", type=Path,
                        default=Path("data/derived/baseline/vector_index_audit.json"))
    args = parser.parse_args()

    index = json.loads((args.runtime_dir / "index.json").read_text(encoding="utf-8"))
    audit = json.loads(args.input_audit.read_text(encoding="utf-8"))
    manifest_hash = sha256((args.chunks_dir / "manifest.json").read_bytes()).hexdigest()
    if index["manifest_sha256"] != manifest_hash:
        raise ValueError("Chunk manifest differs from the indexed snapshot")
    if index["package_id"] is not None or index.get("source_files"):
        raise ValueError("This audit requires an index of all source packages")

    url = index.get("qdrant_url")
    client = QdrantClient(url=url) if url else QdrantClient(path=str(args.runtime_dir / "qdrant"))
    try:
        content_count = client.count(index["collection"], exact=True).count
        profile_count = client.count(index["profile_collection"], exact=True).count
        by_kind = {}
        for kind, expected in audit["embedding_views_by_kind"].items():
            condition = models.FieldCondition(key="chunk_kind", match=models.MatchValue(value=kind))
            actual = client.count(index["collection"],
                                  count_filter=models.Filter(must=[condition]), exact=True).count
            by_kind[kind] = {"actual": actual, "expected": expected, "pass": actual == expected}
    finally:
        client.close()

    expected_content = audit["embedding_views"]
    expected_profiles = audit["source_documents"]
    passed = (content_count == expected_content and profile_count == expected_profiles
              and all(item["pass"] for item in by_kind.values()))
    report = {
        "pass": passed,
        "manifest_sha256": manifest_hash,
        "content_vectors": {"actual": content_count, "expected": expected_content},
        "profile_vectors": {"actual": profile_count, "expected": expected_profiles},
        "by_kind": by_kind,
        "scope": "vector counts and source snapshot; not retrieval or legal correctness",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
