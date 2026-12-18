"""Inspect local embedding views before building a vector index."""

from __future__ import annotations

import argparse
import json
import urllib.request
from collections import Counter
from pathlib import Path


def audit(chunks_root: Path, probe_ollama: bool = False, ollama_url: str = "http://127.0.0.1:11434") -> dict:
    manifest = json.loads((chunks_root / "manifest.json").read_text(encoding="utf-8"))
    kinds = Counter()
    split_kinds = Counter()
    lengths = []
    split_examples = []
    empty_views = 0
    longest_by_kind = {}
    for entry in manifest:
        path = chunks_root / entry["output_dir"] / "chunks.jsonl"
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                kind = row["metadata"].get("chunk_kind", row["metadata"].get("content_kind", "unknown"))
                kinds[kind] += 1
                views = row["metadata"].get("embedding_views", [])
                if len(views) > 1:
                    split_kinds[kind] += 1
                    if len(split_examples) < 20:
                        split_examples.append({
                            "source_file": row["source_file"],
                            "chunk_id": row["chunk_id"],
                            "kind": kind,
                            "views": len(views),
                            "source_characters": len(row["display_text"]),
                        })
                for view in views:
                    text = "\n".join((view.get("breadcrumb", ""), view.get("context", ""), view["text"]))
                    lengths.append(len("Document: " + " ".join(text.split())))
                    candidate = "Document: " + " ".join(text.split())
                    if kind not in longest_by_kind or len(candidate) > len(longest_by_kind[kind]):
                        longest_by_kind[kind] = candidate
                    if not view["text"].strip():
                        empty_views += 1
    lengths.sort()
    report = {
        "source_documents": len(manifest),
        "chunks_by_kind": dict(kinds),
        "embedding_views": len(lengths),
        "maximum_input_characters": lengths[-1] if lengths else 0,
        "p95_input_characters": lengths[int(.95 * (len(lengths) - 1))] if lengths else 0,
        "empty_views": empty_views,
        "chunks_split_across_views_by_kind": dict(split_kinds),
        "split_examples": split_examples,
        "notice": "Character counts are not model token counts; run Ollama with truncate=false to verify acceptance.",
    }
    if probe_ollama:
        request = urllib.request.Request(
            f"{ollama_url.rstrip('/')}/api/embed",
            data=json.dumps({"model": "corvojaeger/jina-embeddings-v5-text-small",
                             "input": list(longest_by_kind.values()), "truncate": False}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=300) as response:
            body = json.load(response)
        vectors = body.get("embeddings", [])
        if len(vectors) != len(longest_by_kind) or any(len(vector) != 1024 for vector in vectors):
            raise ValueError("Ollama returned the wrong embedding count or dimension")
        report["ollama_probe"] = {
            "model": "corvojaeger/jina-embeddings-v5-text-small",
            "longest_view_per_kind_accepted": list(longest_by_kind),
            "vector_dimension": 1024,
            "prompt_eval_count": body.get("prompt_eval_count"),
            "scope": "Only the longest character view for each chunk kind was sent to Ollama.",
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument("--output", type=Path, default=Path("data/derived/baseline/embedding_input_audit.json"))
    parser.add_argument("--probe-ollama", action="store_true")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    args = parser.parse_args()
    report = audit(args.chunks_dir, args.probe_ollama, args.ollama_url)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "split_examples"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
