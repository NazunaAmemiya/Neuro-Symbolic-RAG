"""Inspect local embedding views before building a vector index."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.embedding_batches import model_input


def audit(chunks_root: Path, probe_ollama: bool = False, ollama_url: str = "http://127.0.0.1:11434") -> dict:
    manifest = json.loads((chunks_root / "manifest.json").read_text(encoding="utf-8"))
    kinds = Counter()
    view_kinds = Counter()
    split_kinds = Counter()
    lengths = []
    byte_lengths = []
    split_examples = []
    empty_views = 0
    longest_by_kind = {}
    profile_bytes = []
    for entry in manifest:
        path = chunks_root / entry["output_dir"] / "chunks.jsonl"
        first_nonempty = True
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if first_nonempty and row["display_text"].strip():
                    profile_bytes.append((len(model_input("Document", row["display_text"]).encode("utf-8")),
                                          row["source_file"]))
                    first_nonempty = False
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
                    if view["text"].strip():
                        view_kinds[kind] += 1
                    text = "\n".join((view.get("breadcrumb", ""), view.get("context", ""), view["text"]))
                    lengths.append(len("Document: " + " ".join(text.split())))
                    candidate = model_input("Document", text)
                    byte_lengths.append(len(candidate.encode("utf-8")))
                    if kind not in longest_by_kind or len(candidate) > len(longest_by_kind[kind]):
                        longest_by_kind[kind] = candidate
                    if not view["text"].strip():
                        empty_views += 1
    lengths.sort()
    byte_lengths.sort()
    profile_bytes.sort(reverse=True)
    report = {
        "source_documents": len(manifest),
        "chunks_by_kind": dict(kinds),
        "embedding_views_by_kind": dict(view_kinds),
        "embedding_views": len(lengths),
        "maximum_input_characters": lengths[-1] if lengths else 0,
        "p95_input_characters": lengths[int(.95 * (len(lengths) - 1))] if lengths else 0,
        "maximum_input_utf8_bytes": byte_lengths[-1] if byte_lengths else 0,
        "p95_input_utf8_bytes": byte_lengths[int(.95 * (len(byte_lengths) - 1))] if byte_lengths else 0,
        "views_over_default_8192_byte_limit": sum(size > 8192 for size in byte_lengths),
        "maximum_profile_utf8_bytes": profile_bytes[0][0] if profile_bytes else 0,
        "longest_profile_source": profile_bytes[0][1] if profile_bytes else None,
        "profiles_over_default_8192_byte_limit": sum(size > 8192 for size, _ in profile_bytes),
        "empty_views": empty_views,
        "chunks_split_across_views_by_kind": dict(split_kinds),
        "split_examples": split_examples,
        "notice": "Character and UTF-8 byte counts are not model token counts; probe Ollama with truncate=false to verify acceptance.",
    }
    if probe_ollama:
        token_counts = {}
        for kind, candidate in longest_by_kind.items():
            request = urllib.request.Request(
                f"{ollama_url.rstrip('/')}/api/embed",
                data=json.dumps({"model": "corvojaeger/jina-embeddings-v5-text-small",
                                 "input": [candidate], "truncate": False},
                                ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=300) as response:
                body = json.load(response)
            vectors = body.get("embeddings", [])
            if len(vectors) != 1 or len(vectors[0]) != 1024:
                raise ValueError(f"Ollama returned the wrong embedding count or dimension for {kind}")
            token_counts[kind] = body.get("prompt_eval_count")
        report["ollama_probe"] = {
            "model": "corvojaeger/jina-embeddings-v5-text-small",
            "longest_view_per_kind_accepted": list(longest_by_kind),
            "vector_dimension": 1024,
            "prompt_eval_count_by_kind": token_counts,
            "scope": "One request per chunk kind, using its longest character view.",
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
