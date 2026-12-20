"""Export the phase-one KG pilot to ignored local data for review."""

import argparse
import json
from pathlib import Path

from backend.app.graph.pilot import build_graph


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument("--config", type=Path, default=Path("config/kg-phase1-pilot.json"))
    parser.add_argument("--output", type=Path, default=Path("data/derived/kg-phase1/graph.json"))
    args = parser.parse_args()
    graph = build_graph(args.chunks_dir, json.loads(args.config.read_text(encoding="utf-8")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "source_files": len(graph["source_files"]),
                      "nodes": len(graph["nodes"]), "edges": len(graph["edges"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
