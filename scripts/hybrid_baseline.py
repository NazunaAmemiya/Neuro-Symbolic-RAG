"""Local Jina dense + BM25 baseline for a small legal document package."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from hashlib import sha256
from pathlib import Path

from fastembed import SparseTextEmbedding
from qdrant_client import QdrantClient, models

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.baseline_source import PACKAGE, breadcrumb, iter_document_rows, load_entries

MODEL = "corvojaeger/jina-embeddings-v5-text-small"
COLLECTION = "phase1_jina_bm25_content"
PROFILES = "phase1_jina_bm25_profiles"
DIMENSION = 1024


def jina_embed(texts: list[str], role: str, model: str, url: str) -> list[list[float]]:
    """Preserve input order while reducing an Ollama batch rejected for size/load."""
    if not texts:
        return []
    inputs = [f"{role}: {' '.join(text.split())}" for text in texts]
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/embed",
        data=json.dumps({"model": model, "input": inputs, "truncate": False}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            body = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code not in {400, 413, 429, 500, 502, 503, 504}:
            raise
        if len(texts) == 1:
            raise ValueError(
                f"Ollama rejected one {role} input ({len(inputs[0])} characters, "
                f"HTTP {error.code}); inspect the input and model before retrying"
            ) from error
        middle = len(texts) // 2
        print(f"Ollama HTTP {error.code}; retrying {len(texts)} inputs as "
              f"{middle}+{len(texts)-middle}", file=sys.stderr, flush=True)
        return (jina_embed(texts[:middle], role, model, url)
                + jina_embed(texts[middle:], role, model, url))
    vectors = body.get("embeddings", [])
    if len(vectors) != len(texts) or any(len(v) != DIMENSION for v in vectors):
        raise ValueError("Ollama returned an unexpected embedding count or dimension")
    return vectors


def ollama_model_digest(model: str, url: str) -> str:
    with urllib.request.urlopen(f"{url.rstrip('/')}/api/tags", timeout=30) as response:
        models = json.load(response)["models"]
    candidate = model if ":" in model else f"{model}:latest"
    for item in models:
        if item["name"] == candidate:
            return item["digest"]
    raise ValueError(f"Ollama model is not installed: {candidate}")


def bm25_model(runtime: Path):
    # FastEmbed has no Vietnamese stemmer. Preserve Unicode terms without English stemming.
    return SparseTextEmbedding(model_name="Qdrant/bm25", language="english",
                               disable_stemmer=True, stopwords=[], cache_dir=str(runtime / "models"))


def point_id(chunk_id: str, view: str) -> int:
    return int(sha256(f"{chunk_id}:{view}".encode()).hexdigest()[:15], 16)


def qdrant_client(runtime: Path, url: str | None) -> QdrantClient:
    return QdrantClient(url=url) if url else QdrantClient(path=str(runtime / "qdrant"))


def upsert(db, sparse_model, batch: list[tuple], collection: str, model: str, url: str):
    texts = [item[2] for item in batch]
    dense = jina_embed(texts, "Document", model, url)
    sparse = list(sparse_model.embed(texts))
    points = []
    for (row, view, _, path, context), dense_vector, sparse_vector in zip(batch, dense, sparse, strict=True):
        points.append(models.PointStruct(
            id=point_id(row["chunk_id"], view),
            vector={"dense": dense_vector, "bm25": models.SparseVector(
                indices=sparse_vector.indices.tolist(), values=sparse_vector.values.tolist())},
            payload={"chunk_id": row["chunk_id"], "document_id": row["document_id"],
                     "source_file": row["source_file"], "package_id": row["package_id"],
                     "parent_document_id": row["parent_document_id"],
                     "source_role": row["source_role"], "level": row.get("level"),
                     "labels": row.get("labels", {}),
                     "structure": row.get("structure", {}),
                     "parent_ids": row.get("parent_ids", []),
                     "owner_node_id": row["owner_node_id"],
                     "admin": row.get("admin", {}),
                     "chunk_kind": row["metadata"].get("chunk_kind", row["metadata"].get("content_kind")),
                     "breadcrumb": path, "context": context, "view": view},
        ))
    db.upsert(collection, points=points, wait=True)


def index(chunks_root: Path, runtime: Path, package: str | None, model: str,
          ollama_url: str, qdrant_url: str | None, batch_size: int = 16,
          source_files: list[str] | None = None):
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    entries = load_entries(chunks_root, package)
    if source_files:
        selected = set(source_files)
        entries = [entry for entry in entries if entry["source_file"] in selected]
        missing = selected - {entry["source_file"] for entry in entries}
        if missing:
            raise ValueError(f"Source files not found: {sorted(missing)}")
    runtime.mkdir(parents=True, exist_ok=True)
    sparse_model = bm25_model(runtime)
    model_digest = ollama_model_digest(model, ollama_url)
    manifest_hash = sha256((chunks_root / "manifest.json").read_bytes()).hexdigest()
    profile = "jina_v5_document_query_context_views_v1"
    index_schema_version = 2
    build_id = sha256(json.dumps([manifest_hash, package, sorted(source_files or []),
                                  model, model_digest, profile, index_schema_version]).encode()).hexdigest()[:12]
    content_collection = f"{COLLECTION}_{build_id}"
    profile_collection = f"{PROFILES}_{build_id}"
    db = qdrant_client(runtime, qdrant_url)
    try:
        for collection in (content_collection, profile_collection):
            if db.collection_exists(collection):
                raise ValueError(f"Staged collection already exists: {collection}; inspect it before retrying")
            db.create_collection(
                collection,
                vectors_config={"dense": models.VectorParams(size=DIMENSION,
                                                             distance=models.Distance.COSINE)},
                sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
            )
        titles = {}
        batch = []
        vectors = 0
        chunks = 0
        for entry in entries:
            for row, nodes in iter_document_rows(chunks_root, entry):
                chunks += 1
                if row["document_id"] not in titles:
                    titles[row["document_id"]] = (row, breadcrumb(row, nodes))
                path = breadcrumb(row, nodes)
                for number, view in enumerate(row["metadata"]["embedding_views"]):
                    body = view["text"].strip()
                    if not body:
                        continue
                    context = view.get("context", "")
                    batch.append((row, str(number), f"{path}\n{context}\n{body}", path, context))
                    if len(batch) >= batch_size:
                        upsert(db, sparse_model, batch, content_collection, model, ollama_url)
                        vectors += len(batch)
                        batch.clear()
                        if vectors % 320 == 0:
                            print(f"indexed {vectors} content vectors", file=sys.stderr, flush=True)
        if batch:
            upsert(db, sparse_model, batch, content_collection, model, ollama_url)
            vectors += len(batch)
        profiles = [(row, "title", row["display_text"].strip(), path, "")
                    for row, path in titles.values()]
        for start in range(0, len(profiles), batch_size):
            upsert(db, sparse_model, profiles[start:start + batch_size], profile_collection, model, ollama_url)
        content_count = db.count(content_collection, exact=True).count
        profile_count = db.count(profile_collection, exact=True).count
        if content_count != vectors or profile_count != len(profiles):
            raise ValueError(f"Index count mismatch: content {content_count}/{vectors}, "
                             f"profiles {profile_count}/{len(profiles)}")
    finally:
        db.close()
    result = {"package_id": package, "source_files": sorted(source_files or []),
              "model": model, "model_digest": model_digest,
              "embedding_profile": profile, "index_schema_version": index_schema_version,
              "embedding_batch_size": batch_size, "dense_dimension": DIMENSION,
              "documents": len(entries),
              "chunks": chunks, "content_vectors": vectors, "profile_vectors": len(profiles),
              "collection": content_collection, "profile_collection": profile_collection,
              "qdrant_url": qdrant_url,
              "manifest_sha256": manifest_hash}
    pending = runtime / "index.pending.json"
    pending.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(runtime / "index.json")
    return result


def search_collection(db, collection: str, vector: list[float], sparse_vector,
                      limit: int, strategy: str = "hybrid"):
    query = models.SparseVector(indices=sparse_vector.indices.tolist(),
                                values=sparse_vector.values.tolist())
    if strategy == "dense":
        return db.query_points(collection, query=vector, using="dense", limit=limit,
                               with_payload=True).points
    if strategy == "bm25":
        return db.query_points(collection, query=query, using="bm25", limit=limit,
                               with_payload=True).points
    return db.query_points(
        collection,
        prefetch=[models.Prefetch(query=vector, using="dense", limit=max(limit * 3, 10)),
                  models.Prefetch(query=query, using="bm25", limit=max(limit * 3, 10))],
        query=models.FusionQuery(fusion=models.Fusion.RRF), limit=limit,
        with_payload=True,
    ).points


def deepseek_generate_answer(question: str, citations: list[dict], model: str) -> str:
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise ValueError("DEEPSEEK_API_KEY is required for cloud generation")
    evidence = "\n\n".join(
        f"[{i}] Tệp: {item['source_file']}\nTiêu đề: {item['document_heading']}\n"
        f"Ngữ cảnh: {item.get('context', '')}\nĐoạn: {item['excerpt']}"
        for i, item in enumerate(citations[:5], 1)
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "Bạn trả lời câu hỏi về biểu mẫu pháp luật chỉ bằng căn cứ được cung cấp. "
                "Chọn đúng một biểu mẫu phù hợp nhất, trả lời một câu và ghi số nguồn [n]. "
                "Nếu căn cứ không đủ hoặc mâu thuẫn, nói 'Không đủ căn cứ'. "
                "Không tự suy đoán hiệu lực pháp lý."
            )},
            {"role": "user", "content": f"Câu hỏi: {question}\n\nCăn cứ:\n{evidence}"},
        ],
        "thinking": {"type": "disabled"},
        "max_tokens": 256,
        "stream": False,
    }
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        body = json.load(response)
    choice = body["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise RuntimeError(f"DeepSeek response did not finish normally: {choice.get('finish_reason')}")
    answer = choice["message"]["content"].strip()
    if not answer:
        raise RuntimeError("DeepSeek returned an empty answer")
    return answer


def ask(question: str, chunks_root: Path, runtime: Path, top_k: int,
        mode: str, ollama_url: str,
        qdrant_url: str | None = None, deepseek_model: str | None = None,
        strategy: str = "hybrid"):
    metadata = json.loads((runtime / "index.json").read_text(encoding="utf-8"))
    if sha256((chunks_root / "manifest.json").read_bytes()).hexdigest() != metadata["manifest_sha256"]:
        raise ValueError("Chunk manifest changed; rebuild the index")
    if metadata.get("model_digest") and ollama_model_digest(metadata["model"], ollama_url) != metadata["model_digest"]:
        raise ValueError("Ollama embedding model changed; rebuild the index")
    vector = jina_embed([question], "Query", metadata["model"], ollama_url)[0]
    sparse_vector = next(bm25_model(runtime).query_embed(question))
    db = qdrant_client(runtime, qdrant_url or metadata.get("qdrant_url"))
    try:
        found = []
        if mode in {"mixed", "profile"}:
            limit = min(3, top_k) if mode == "mixed" else top_k
            found.extend((point, "profile") for point in search_collection(
                db, metadata["profile_collection"], vector, sparse_vector, limit, strategy))
        if mode in {"mixed", "content"}:
            found.extend((point, "content") for point in search_collection(
                db, metadata["collection"], vector, sparse_vector, max(top_k * 4, 20), strategy))
    finally:
        db.close()
    wanted = {point.payload["chunk_id"] for point, _ in found}
    document_ids = {point.payload["document_id"] for point, _ in found}
    by_id = {}
    headings = {}
    allowed_sources = set(metadata.get("source_files") or [])
    for entry in load_entries(chunks_root, metadata["package_id"]):
        if allowed_sources and entry["source_file"] not in allowed_sources:
            continue
        if entry["document_id"] not in document_ids:
            continue
        for row, _ in iter_document_rows(chunks_root, entry):
            headings.setdefault(row["document_id"], row)
            if row["chunk_id"] in wanted:
                by_id[row["chunk_id"]] = row
            if len(by_id) == len(wanted) and len(headings) == len(document_ids):
                break
    if len(by_id) != len(wanted):
        raise ValueError("Retrieved chunk is missing from the local chunk snapshot")
    citations = []
    seen = set()
    for point, kind in found:
        payload = point.payload
        chunk_id = payload["chunk_id"]
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        row = by_id[chunk_id]
        heading = headings[row["document_id"]]
        citations.append({"chunk_id": chunk_id, "source_file": row["source_file"],
                          "excerpt": " ".join(row["display_text"].split())[:700],
                          "document_heading": " ".join(heading["display_text"].split())[:300],
                          "heading_chunk_id": heading["chunk_id"], "retrieval_kind": kind,
                          "score": round(point.score, 4), "breadcrumb": payload["breadcrumb"],
                          "context": payload.get("context", ""),
                          "admin": payload.get("admin", {})})
        if len(citations) >= top_k:
            break
    answer = ("Các nguồn ứng viên: " + "; ".join(
        f"[{number}] {item['excerpt'][:200]}" for number, item in enumerate(citations, 1)
    )) if citations else "Không đủ căn cứ"
    if deepseek_model and citations:
        answer = deepseek_generate_answer(question, citations, deepseek_model)
    return {"question": question, "answer": answer,
            "answer_mode": "deepseek" if deepseek_model else "candidates",
            "citations": citations, "scope": metadata["package_id"],
            "retrieval_mode": mode, "search_strategy": strategy}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["index", "ask", "evaluate"])
    parser.add_argument("--question")
    parser.add_argument("--package", default=PACKAGE)
    parser.add_argument("--all-packages", action="store_true", help="Index every source package")
    parser.add_argument("--source-file", action="append", help="Exact relative source file; repeat to index a review sample")
    parser.add_argument("--embedding-batch-size", type=int, default=16,
                        help="Maximum inputs per Ollama request; rejected batches are halved")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--deepseek-model", help="Opt in to cloud generation, e.g. deepseek-flash")
    parser.add_argument("--qdrant-url", help="Qdrant server URL; omitted uses local mode")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--retrieval-mode", choices=["mixed", "profile", "content"], default="mixed")
    parser.add_argument("--search-strategy", choices=["hybrid", "dense", "bm25"], default="hybrid")
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument("--runtime-dir", type=Path, default=Path("data/runtime/hybrid_baseline"))
    parser.add_argument("--evaluation", type=Path, default=Path("config/baseline-evaluation.sample.json"))
    args = parser.parse_args()
    if args.command == "index":
        result = index(args.chunks_dir, args.runtime_dir,
                       None if args.all_packages else args.package, args.model,
                       args.ollama_url, args.qdrant_url, args.embedding_batch_size,
                       args.source_file)
    elif args.command == "ask":
        if not args.question:
            parser.error("--question is required")
        result = ask(args.question, args.chunks_dir, args.runtime_dir, args.top_k,
                     args.retrieval_mode, args.ollama_url,
                     args.qdrant_url, args.deepseek_model, args.search_strategy)
    else:
        dataset = json.loads(args.evaluation.read_text(encoding="utf-8"))
        rows = []
        for item in dataset["questions"]:
            answer = ask(item["question"], args.chunks_dir, args.runtime_dir, args.top_k,
                         args.retrieval_mode, args.ollama_url,
                         args.qdrant_url, args.deepseek_model, args.search_strategy)
            citations = answer["citations"]
            rows.append({"id": item["id"],
                         "hit_at_1": bool(citations and citations[0]["chunk_id"] in item["expected_chunk_ids"]),
                         "source_hit_at_1": bool(citations and citations[0]["source_file"] == item["expected_source_file"]),
                         "hit_at_k": any(c["chunk_id"] in item["expected_chunk_ids"] for c in citations),
                         "source_hit_at_k": any(c["source_file"] == item["expected_source_file"]
                                                for c in citations),
                         "retrieved_chunk_ids": [c["chunk_id"] for c in citations],
                         "answer": answer["answer"]})
        result = {"questions": len(rows), "mode": args.retrieval_mode,
                  "strategy": args.search_strategy,
                  "hit_at_1": sum(row["hit_at_1"] for row in rows),
                  "source_hit_at_1": sum(row["source_hit_at_1"] for row in rows),
                  "hit_at_k": sum(row["hit_at_k"] for row in rows),
                  "source_hit_at_k": sum(row["source_hit_at_k"] for row in rows), "results": rows}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
