"""Load an exported graph into the dedicated local Neo4j pilot."""

import argparse
import json
import os
from pathlib import Path

from neo4j import GraphDatabase

from backend.app.graph.neo4j_store import publish


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--graph", type=Path, default=Path("data/derived/kg-phase1/graph.json"))
    parser.add_argument("--uri", default="bolt://127.0.0.1:7688")
    args = parser.parse_args()
    secret_file = Path("data/runtime/neo4j/password.txt")
    password = os.environ.get("NEO4J_PASSWORD") or (
        secret_file.read_text(encoding="utf-8").strip() if secret_file.is_file() else None
    )
    if not password:
        raise SystemExit("Set NEO4J_PASSWORD in the local environment")
    graph = json.loads(args.graph.read_text(encoding="utf-8"))
    with GraphDatabase.driver(args.uri, auth=("neo4j", password)) as driver:
        driver.verify_connectivity()
        publish(driver, graph)
    print(f"Loaded {len(graph['nodes'])} nodes and {len(graph['edges'])} edges")


if __name__ == "__main__":
    main()
