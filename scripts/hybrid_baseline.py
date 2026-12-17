"""Local Jina dense + BM25 baseline for a small legal document package."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from hashlib import sha256
from pathlib import Path

from fastembed import SparseTextEmbedding
from qdrant_client import QdrantClient, models

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.baseline_source import PACKAGE, breadcrumb, load_rows

MODEL = "corvojaeger/jina-embeddings-v5-text-small"
COLLECTION = "phase1_jina_bm25_content"
PROFILES = "phase1_jina_bm25_profiles"
DIMENSION = 1024


def jina_embed(texts: list[str], role: str, model: str, url: str) -> list[list[float]]:
    inputs = [f"{role}: {' '.join(text.split())}" for text in texts]
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/embed",
        data=json.dumps({"model": model, "input": inputs, "truncate": False}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        body = json.load(response)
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
    for (row, view, _, path), dense_vector, sparse_vector in zip(batch, dense, sparse, strict=True):
        points.append(models.PointStruct(
            id=point_id(row["chunk_id"], view),
            vector={"dense": dense_vector, "bm25": models.SparseVector(
                indices=sparse_vector.indices.tolist(), values=sparse_vector.values.tolist())},
            payload={"chunk_id": row["chunk_id"], "document_id": row["document_id"],
                     "source_file": row["source_file"], "package_id": row["package_id"],
                     "parent_document_id": row["parent_document_id"],
                     "source_role": row["source_role"], "level": row.get("level"),
                     "labels": row.get("labels", {}), "parent_ids": row.get("parent_ids", []),
                     "owner_node_id": row["owner_node_id"],
                     "chunk_kind": row["metadata"].get("chunk_kind"),
                     "breadcrumb": path, "view": view},
        ))
    db.upsert(collection, points=points, wait=True)


def index(chunks_root: Path, runtime: Path, package: str, model: str,
          ollama_url: str, qdrant_url: str | None):
    entries, rows, nodes = load_rows(chunks_root, package)
    runtime.mkdir(parents=True, exist_ok=True)
    sparse_model = bm25_model(runtime)
    model_digest = ollama_model_digest(model, ollama_url)
    db = qdrant_client(runtime, qdrant_url)
    try:
        for collection in (COLLECTION, PROFILES):
            if db.collection_exists(collection):
                db.delete_collection(collection)
            db.create_collection(
                collection,
                vectors_config={"dense": models.VectorParams(size=DIMENSION,
                                                             distance=models.Distance.COSINE)},
                sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
            )
        titles = {}
        batch = []
        vectors = 0
        for row in rows:
            titles.setdefault(row["document_id"], row)
            path = breadcrumb(row, nodes[row["document_id"]])
            for number, view in enumerate(row["metadata"]["embedding_views"]):
                body = view["text"].strip()
                if not body:
                    continue
                batch.append((row, str(number), f"{path}\n{body}", path))
                if len(batch) >= 16:
                    upsert(db, sparse_model, batch, COLLECTION, model, ollama_url)
                    vectors += len(batch)
                    batch.clear()
                    if vectors % 320 == 0:
                        print(f"indexed {vectors} content vectors", file=sys.stderr, flush=True)
        if batch:
            upsert(db, sparse_model, batch, COLLECTION, model, ollama_url)
            vectors += len(batch)
        profiles = [(row, "title", row["display_text"].strip(),
                     breadcrumb(row, nodes[row["document_id"]])) for row in titles.values()]
        for start in range(0, len(profiles), 16):
            upsert(db, sparse_model, profiles[start:start + 16], PROFILES, model, ollama_url)
    finally:
        db.close()
    result = {"package_id": package, "model": model, "model_digest": model_digest,
              "documents": len(entries),
              "chunks": len(rows), "content_vectors": vectors, "profile_vectors": len(profiles),
              "collection": COLLECTION, "profile_collection": PROFILES,
              "qdrant_url": qdrant_url,
              "manifest_sha256": sha256((chunks_root / "manifest.json").read_bytes()).hexdigest()}
    (runtime / "index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def search_collection(db, collection: str, vector: list[float], sparse_vector, limit: int):
    query = models.SparseVector(indices=sparse_vector.indices.tolist(),
                                values=sparse_vector.values.tolist())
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
        f"Đoạn: {item['excerpt']}" for i, item in enumerate(citations[:5], 1)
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
        qdrant_url: str | None = None, deepseek_model: str | None = None):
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
                db, metadata["profile_collection"], vector, sparse_vector, limit))
        if mode in {"mixed", "content"}:
            found.extend((point, "content") for point in search_collection(
                db, metadata["collection"], vector, sparse_vector, max(top_k * 4, 20)))
    finally:
        db.close()
    _, rows, _ = load_rows(chunks_root, metadata["package_id"])
    by_id = {row["chunk_id"]: row for row in rows}
    headings = {}
    for row in rows:
        headings.setdefault(row["document_id"], row)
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
                          "score": round(point.score, 4), "breadcrumb": payload["breadcrumb"]})
        if len(citations) >= top_k:
            break
    answer = ("Các nguồn ứng viên: " + "; ".join(
        f"[{number}] {item['document_heading']}" for number, item in enumerate(citations, 1)
    )) if citations else "Không đủ căn cứ"
    if deepseek_model and citations:
        answer = deepseek_generate_answer(question, citations, deepseek_model)
    return {"question": question, "answer": answer,
            "answer_mode": "deepseek" if deepseek_model else "candidates",
            "citations": citations, "scope": metadata["package_id"], "retrieval_mode": mode}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["index", "ask", "evaluate"])
    parser.add_argument("--question")
    parser.add_argument("--package", default=PACKAGE)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--deepseek-model", help="Opt in to cloud generation, e.g. deepseek-flash")
    parser.add_argument("--qdrant-url", help="Qdrant server URL; omitted uses local mode")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--retrieval-mode", choices=["mixed", "profile", "content"], default="mixed")
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument("--runtime-dir", type=Path, default=Path("data/runtime/hybrid_baseline"))
    parser.add_argument("--evaluation", type=Path, default=Path("config/baseline-evaluation.sample.json"))
    args = parser.parse_args()
    if args.command == "index":
        result = index(args.chunks_dir, args.runtime_dir, args.package, args.model,
                       args.ollama_url, args.qdrant_url)
    elif args.command == "ask":
        if not args.question:
            parser.error("--question is required")
        result = ask(args.question, args.chunks_dir, args.runtime_dir, args.top_k,
                     args.retrieval_mode, args.ollama_url,
                     args.qdrant_url, args.deepseek_model)
    else:
        dataset = json.loads(args.evaluation.read_text(encoding="utf-8"))
        rows = []
        for item in dataset["questions"]:
            answer = ask(item["question"], args.chunks_dir, args.runtime_dir, args.top_k,
                         args.retrieval_mode, args.ollama_url,
                         args.qdrant_url, args.deepseek_model)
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
                  "hit_at_1": sum(row["hit_at_1"] for row in rows),
                  "source_hit_at_1": sum(row["source_hit_at_1"] for row in rows),
                  "hit_at_k": sum(row["hit_at_k"] for row in rows),
                  "source_hit_at_k": sum(row["source_hit_at_k"] for row in rows), "results": rows}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
