"""Run the existing Qdrant baseline, then inspect bounded Neo4j expansion."""

import argparse
import json
import os
import sys
from hashlib import sha256
from pathlib import Path

from hybrid_baseline import ask
from neo4j import GraphDatabase

from backend.app.graph.expansion import context_chunks, expand_anchors, source_rows
from backend.app.graph.grounding import ground_question


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument("--runtime-dir", type=Path, default=Path("data/runtime/full_corpus"))
    parser.add_argument("--graph", type=Path, default=Path("data/derived/kg-phase1/graph.json"))
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--uri", default="bolt://127.0.0.1:7688")
    args = parser.parse_args()
    if args.top_k < 1:
        raise SystemExit("--top-k must be positive")
    graph = json.loads(args.graph.read_text(encoding="utf-8"))
    manifest_digest = sha256((args.chunks_dir / "manifest.json").read_bytes()).hexdigest()
    if graph["manifest_sha256"] != manifest_digest:
        raise SystemExit("KG snapshot differs from local chunks; rebuild and review the graph")
    source_files = set(graph["source_files"])
    # Keep the baseline's existing source routing. The graph may cover only a
    # subset of its corpus, so only its matching anchors can be expanded.
    baseline = ask(args.question, args.chunks_dir, args.runtime_dir, args.top_k,
                   "content", "http://127.0.0.1:11434")
    rows = source_rows(args.chunks_dir, source_files)
    secret = Path("data/runtime/neo4j/password.txt")
    password = os.environ.get("NEO4J_PASSWORD") or (secret.read_text().strip() if secret.is_file() else None)
    if not password:
        raise SystemExit("Start Neo4j pilot first or set NEO4J_PASSWORD")
    with GraphDatabase.driver(args.uri, auth=("neo4j", password)) as driver:
        grounding = ground_question(driver, args.question)
        form_files = {row["source_file"] for row in grounding["candidates"]
                      if row["kind"] == "attachment_file"}
        eligible = source_files & form_files if form_files else source_files
        if grounding["status"] in {"not_in_corpus", "ambiguous", "no_match"}:
            eligible = set()
        anchors = [{"chunk_id": citation["chunk_id"],
                    "owner_node_id": rows[citation["chunk_id"]]["owner_node_id"],
                    "source_file": citation["source_file"]}
                   for citation in baseline["citations"]
                   if citation["chunk_id"] in rows and citation["source_file"] in eligible]
        expansion = expand_anchors(driver, anchors, graph["package_id"], max_anchors=args.top_k)
    related = context_chunks(expansion, rows,
                             {item["chunk_id"] for item in baseline["citations"]})
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({"question": args.question,
                      "qdrant_citations": baseline["citations"],
                      "grounding": grounding,
                      "graph_expansion": expansion,
                      "related_context_chunks": related,
                      "scope": "bounded structural evidence candidates; no graph-generated legal answer"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
