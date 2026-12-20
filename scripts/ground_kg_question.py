"""Resolve a question against the local pilot graph and show its structural edges."""

import argparse
import json
import os
import sys
from pathlib import Path

from neo4j import GraphDatabase

from backend.app.graph.relation_grounding import ground_relation


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--uri", default="bolt://127.0.0.1:7688")
    args = parser.parse_args()
    secret = Path("data/runtime/neo4j/password.txt")
    password = os.environ.get("NEO4J_PASSWORD") or (secret.read_text().strip() if secret.is_file() else None)
    if not password:
        raise SystemExit("Start Neo4j pilot first or set NEO4J_PASSWORD")
    with GraphDatabase.driver(args.uri, auth=("neo4j", password)) as driver:
        result = ground_relation(driver, args.question)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
