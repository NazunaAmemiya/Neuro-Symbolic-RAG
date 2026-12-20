"""Publish one auditable graph snapshot to a local Neo4j database."""

from __future__ import annotations


def publish(driver, graph: dict) -> None:
    package = graph["package_id"]
    with driver.session(database="neo4j") as session:
        session.run("CREATE CONSTRAINT kg_node_id IF NOT EXISTS FOR (n:KgNode) REQUIRE n.id IS UNIQUE").consume()
        session.execute_write(_publish_transaction, graph, package)


def _publish_transaction(tx, graph: dict, package: str) -> None:
    existing = tx.run("""
        MATCH (n:KgNode {package_id: $package})
        RETURN count(n) AS total, collect(DISTINCT n.manifest_sha256) AS digests
    """, package=package).single()
    if existing["total"]:
        actual_nodes = {row["id"]: dict(row) for row in tx.run("""
            MATCH (n:KgNode {package_id: $package})
            RETURN n.id AS id, n.kind AS kind, n.label AS label,
                   n.title AS title, n.package_id AS package_id,
                   n.source_file AS source_file, n.source_role AS source_role,
                   n.parent_id AS parent_id
        """, package=package)}
        expected_nodes = {row["id"]: row for row in graph["nodes"]}
        existing_edges = [dict(row) for row in tx.run("""
            MATCH (a:KgNode {package_id: $package})-[r:CONTAINS|ATTACHED_TO]->(b:KgNode)
            RETURN a.id AS from_id, b.id AS to_id, type(r) AS edge_type,
                   r.basis AS basis
        """, package=package)]
        expected_edges = {(row["from"], row["to"], row["type"], row["basis"])
                          for row in graph["edges"]}
        actual_edges = {(row["from_id"], row["to_id"], row["edge_type"], row["basis"])
                        for row in existing_edges}
        if (existing["total"] == len(graph["nodes"])
                and actual_nodes == expected_nodes
                and len(existing_edges) == len(graph["edges"])
                and actual_edges == expected_edges
                and existing["digests"] == [graph["manifest_sha256"]]):
            return
        raise ValueError(f"Package {package} already has a different or partial KG; inspect it first")
    tx.run("""
            UNWIND $rows AS row
            CREATE (n:KgNode)
            SET n.id = row.id, n.kind = row.kind, n.label = row.label,
                n.title = row.title, n.package_id = row.package_id,
                n.source_file = row.source_file, n.source_role = row.source_role,
                n.parent_id = row.parent_id, n.manifest_sha256 = $digest
    """, rows=graph["nodes"], digest=graph["manifest_sha256"]).consume()
    for edge_type in ("CONTAINS", "ATTACHED_TO"):
        rows = [row for row in graph["edges"] if row["type"] == edge_type]
        tx.run(f"""
                UNWIND $rows AS row
                MATCH (a:KgNode {{id: row.from}}), (b:KgNode {{id: row.to}})
                CREATE (a)-[:{edge_type} {{basis: row.basis}}]->(b)
        """, rows=rows).consume()
    actual_nodes = tx.run("MATCH (n:KgNode {package_id: $package}) RETURN count(n) AS total",
                          package=package).single()["total"]
    actual_edges = tx.run("""
            MATCH (a:KgNode {package_id: $package})-[r:CONTAINS|ATTACHED_TO]->(b:KgNode)
            RETURN count(r) AS total
    """, package=package).single()["total"]
    if (actual_nodes, actual_edges) != (len(graph["nodes"]), len(graph["edges"])):
        raise RuntimeError(f"Neo4j count mismatch: {actual_nodes} nodes, {actual_edges} edges")
