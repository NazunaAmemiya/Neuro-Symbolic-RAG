"""Local Jina dense + BM25 baseline for a small legal document package."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
import sys
import unicodedata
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
from scripts.embedding_batches import EmbeddingBatchBuffer, model_input
from scripts.query_routing import route_query
from scripts.table_rerank import unique_table_chunk

MODEL = "corvojaeger/jina-embeddings-v5-text-small"
COLLECTION = "phase1_jina_bm25_content"
PROFILES = "phase1_jina_bm25_profiles"
DIMENSION = 1024


def jina_embed(texts: list[str], role: str, model: str, url: str) -> list[list[float]]:
    """Preserve input order while reducing an Ollama batch rejected for size/load."""
    if not texts:
        return []
    inputs = [model_input(role, text) for text in texts]
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/embed",
        data=json.dumps({"model": model, "input": inputs, "truncate": False},
                        ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            body = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code not in {400, 413, 429, 500, 502, 503, 504}:
            raise
        return split_embedding_request(texts, role, model, url, f"HTTP {error.code}", error)
    except TimeoutError as error:
        return split_embedding_request(texts, role, model, url, "timeout", error)
    except urllib.error.URLError as error:
        if not isinstance(error.reason, TimeoutError):
            raise
        return split_embedding_request(texts, role, model, url, "timeout", error)
    vectors = body.get("embeddings", [])
    if len(vectors) != len(texts) or any(len(v) != DIMENSION for v in vectors):
        raise ValueError("Ollama returned an unexpected embedding count or dimension")
    return vectors


def split_embedding_request(texts: list[str], role: str, model: str, url: str,
                            reason: str, error: Exception) -> list[list[float]]:
    if len(texts) == 1:
        size = len(model_input(role, texts[0]).encode("utf-8"))
        raise ValueError(f"Ollama failed on one {role} input ({size} UTF-8 bytes, "
                         f"{reason}); inspect this view and model") from error
    middle = len(texts) // 2
    print(f"Ollama {reason}; retrying {len(texts)} inputs as "
          f"{middle}+{len(texts)-middle}", file=sys.stderr, flush=True)
    return (jina_embed(texts[:middle], role, model, url)
            + jina_embed(texts[middle:], role, model, url))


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
    for (row, view, text, path, context), dense_vector, sparse_vector in zip(batch, dense, sparse, strict=True):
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
                     "sheet": row["metadata"].get("sheet"),
                     "breadcrumb": path, "context": context, "view": view,
                     "embedding_input_sha256": embedding_input_hash(text)},
        ))
    db.upsert(collection, points=points, wait=True)


def embedding_input_hash(text: str) -> str:
    return sha256(model_input("Document", text).encode("utf-8")).hexdigest()


def upsert_missing(db, sparse_model, batch: list[tuple], collection: str,
                   model: str, url: str, resume: bool) -> int:
    """Reuse only vectors whose exact model input still matches the local chunk."""
    if not resume:
        upsert(db, sparse_model, batch, collection, model, url)
        return len(batch)
    ids = [point_id(row["chunk_id"], view) for row, view, *_ in batch]
    points = db.retrieve(collection, ids=ids, with_payload=True, with_vectors=False)
    existing = {point.id: point.payload for point in points}
    missing = []
    for item, point_key in zip(batch, ids, strict=True):
        payload = existing.get(point_key)
        if payload is None:
            missing.append(item)
        elif (payload.get("chunk_id") != item[0]["chunk_id"]
              or payload.get("view") != item[1]
              or payload.get("embedding_input_sha256") != embedding_input_hash(item[2])):
            raise ValueError(f"Staged vector differs from local embedding input: {point_key}")
    if missing:
        upsert(db, sparse_model, missing, collection, model, url)
    return len(missing)


def ensure_collection(db, collection: str) -> bool:
    """Return whether a compatible staged collection already exists."""
    if not db.collection_exists(collection):
        db.create_collection(
            collection,
            vectors_config={"dense": models.VectorParams(size=DIMENSION,
                                                         distance=models.Distance.COSINE)},
            sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
        return False
    params = db.get_collection(collection).config.params
    dense = params.vectors.get("dense") if isinstance(params.vectors, dict) else None
    sparse = (params.sparse_vectors or {}).get("bm25")
    if (dense is None or dense.size != DIMENSION or dense.distance != models.Distance.COSINE
            or sparse is None or sparse.modifier != models.Modifier.IDF):
        raise ValueError(f"Staged collection has incompatible vector configuration: {collection}")
    return True


def index(chunks_root: Path, runtime: Path, package: str | None, model: str,
          ollama_url: str, qdrant_url: str | None, batch_size: int = 4,
          source_files: list[str] | None = None,
          max_input_bytes: int = 8192, max_request_bytes: int = 24576):
    batch_limits = {"max_items": batch_size, "max_input_bytes": max_input_bytes,
                    "max_request_bytes": max_request_bytes}
    EmbeddingBatchBuffer(**batch_limits)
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
    sparse_profile = "Qdrant/bm25:disable_stemmer:empty_stopwords:english"
    fastembed_version = importlib.metadata.version("fastembed")
    index_schema_version = 4
    build_id = sha256(json.dumps([manifest_hash, package, sorted(source_files or []),
                                  model, model_digest, profile, sparse_profile,
                                  fastembed_version, index_schema_version]).encode()).hexdigest()[:12]
    content_collection = f"{COLLECTION}_{build_id}"
    profile_collection = f"{PROFILES}_{build_id}"
    db = qdrant_client(runtime, qdrant_url)
    try:
        resume_content = ensure_collection(db, content_collection)
        resume_profile = ensure_collection(db, profile_collection)
        titles = {}
        buffer = EmbeddingBatchBuffer(**batch_limits)
        vectors = 0
        new_vectors = 0
        progress_group = 0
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
                    ready = buffer.add((row, str(number), f"{path}\n{context}\n{body}", path, context))
                    if ready:
                        new_vectors += upsert_missing(db, sparse_model, ready, content_collection,
                                                      model, ollama_url, resume_content)
                        vectors += len(ready)
                        if vectors // 320 > progress_group:
                            progress_group = vectors // 320
                            print(f"indexed {vectors} content vectors", file=sys.stderr, flush=True)
        ready = buffer.drain()
        if ready:
            new_vectors += upsert_missing(db, sparse_model, ready, content_collection,
                                          model, ollama_url, resume_content)
            vectors += len(ready)
        profiles = [(row, "title", row["display_text"].strip(), path, "")
                    for row, path in titles.values()]
        new_profiles = 0
        profile_buffer = EmbeddingBatchBuffer(**batch_limits)
        for item in profiles:
            ready = profile_buffer.add(item)
            if ready:
                new_profiles += upsert_missing(db, sparse_model, ready, profile_collection,
                                               model, ollama_url, resume_profile)
        ready = profile_buffer.drain()
        if ready:
            new_profiles += upsert_missing(db, sparse_model, ready, profile_collection,
                                           model, ollama_url, resume_profile)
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
              "sparse_profile": sparse_profile, "fastembed_version": fastembed_version,
              "embedding_batch_size": batch_size, "dense_dimension": DIMENSION,
              "max_input_utf8_bytes": max_input_bytes,
              "max_request_utf8_bytes": max_request_bytes,
              "documents": len(entries),
              "chunks": chunks, "content_vectors": vectors, "profile_vectors": len(profiles),
              "new_content_vectors": new_vectors, "reused_content_vectors": vectors - new_vectors,
              "new_profile_vectors": new_profiles,
              "collection": content_collection, "profile_collection": profile_collection,
              "qdrant_url": qdrant_url,
              "manifest_sha256": manifest_hash}
    pending = runtime / "index.pending.json"
    pending.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(runtime / "index.json")
    return result


def search_collection(db, collection: str, vector: list[float], sparse_vector,
                      limit: int, strategy: str = "hybrid", query_filter=None):
    query = models.SparseVector(indices=sparse_vector.indices.tolist(),
                                values=sparse_vector.values.tolist())
    if strategy == "dense":
        return db.query_points(collection, query=vector, using="dense", query_filter=query_filter, limit=limit,
                               with_payload=True).points
    if strategy == "bm25":
        return db.query_points(collection, query=query, using="bm25", query_filter=query_filter, limit=limit,
                               with_payload=True).points
    return db.query_points(
        collection,
        prefetch=[models.Prefetch(query=vector, using="dense", filter=query_filter,
                                 limit=max(limit * 3, 10)),
                  models.Prefetch(query=query, using="bm25", filter=query_filter,
                                 limit=max(limit * 3, 10))],
        query=models.FusionQuery(fusion=models.Fusion.RRF), limit=limit,
        with_payload=True,
    ).points


def requested_sheet(question: str) -> str | None:
    folded = unicodedata.normalize("NFKD", question).encode("ascii", "ignore").decode().lower()
    match = re.search(r"\bbieu\s*(?:so\s*)?0*(\d{1,2})([a-z]?)\b", folded)
    if not match:
        return None
    return f"Bieu {int(match.group(1)):02d}{match.group(2).upper()}"


def payload_filter(package: str | None = None, source_file: str | None = None,
                   sheet: str | None = None, source_role: str | None = None,
                   chunk_id: str | None = None):
    conditions = [
        models.FieldCondition(key=key, match=models.MatchValue(value=value))
        for key, value in (("package_id", package), ("source_file", source_file),
                           ("sheet", sheet), ("source_role", source_role),
                           ("chunk_id", chunk_id))
        if value
    ]
    return models.Filter(must=conditions) if conditions else None


def deepseek_generate_answer(question: str, citations: list[dict], model: str) -> str:
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise ValueError("DEEPSEEK_API_KEY is required for cloud generation")
    evidence = "\n\n".join(
        f"[{i}] Tệp: {item['source_file']}\nĐoạn: {item['excerpt']}"
        for i, item in enumerate(citations[:5], 1)
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "Bạn trả lời trực tiếp câu hỏi dựa duy nhất trên các đoạn căn cứ được cung cấp. "
                "Chỉ nêu thông tin được hỏi, giữ đúng tên, số liệu và công thức trong căn cứ; "
                "tránh chép thêm nội dung không liên quan từ biểu mẫu. "
                "Chỉ dẫn [n] nếu chính đoạn [n] trực tiếp hỗ trợ kết luận; "
                "không dẫn đoạn khác chỉ vì cùng tệp. "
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
    for attempt in range(2):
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
        if answer.casefold().startswith("không đủ căn cứ"):
            return answer
        numbers = [int(value) for value in re.findall(r"\[(\d+)\]", answer)]
        if numbers and all(1 <= number <= len(citations) for number in numbers):
            return answer
        if attempt == 0:
            payload["messages"].append({"role": "user", "content": (
                "Hãy trả lời lại. Câu trả lời phải dẫn ít nhất một đoạn [n] trực tiếp "
                "hỗ trợ kết luận; chỉ dùng các số nguồn đã cung cấp. Nếu không có "
                "đoạn nào hỗ trợ, trả lời 'Không đủ căn cứ'."
            )})
    return "Không đủ căn cứ"


def ask(question: str, chunks_root: Path, runtime: Path, top_k: int,
        mode: str, ollama_url: str,
        qdrant_url: str | None = None, deepseek_model: str | None = None,
        strategy: str = "hybrid", sheet_routing: bool = False,
        package_filter: str | None = None, source_file_filter: str | None = None,
        auto_route: bool = True):
    metadata = json.loads((runtime / "index.json").read_text(encoding="utf-8"))
    if sheet_routing:
        selected_sources = metadata.get("source_files") or []
        scoped_sources = [source_file_filter] if source_file_filter else selected_sources
        if not scoped_sources or not all(
                source.lower().endswith((".xlsx", ".xlsm")) for source in scoped_sources):
            raise ValueError("Sheet routing requires an explicit Excel source file filter")
    if sha256((chunks_root / "manifest.json").read_bytes()).hexdigest() != metadata["manifest_sha256"]:
        raise ValueError("Chunk manifest changed; rebuild the index")
    if (metadata.get("fastembed_version")
            and importlib.metadata.version("fastembed") != metadata["fastembed_version"]):
        raise ValueError("FastEmbed BM25 version changed; rebuild the index")
    if metadata.get("model_digest") and ollama_model_digest(metadata["model"], ollama_url) != metadata["model_digest"]:
        raise ValueError("Ollama embedding model changed; rebuild the index")
    routing = (route_query(question, load_entries(chunks_root, metadata["package_id"]))
               if auto_route and not package_filter and not source_file_filter else None)
    if routing and routing["missing_document"] and not package_filter and not source_file_filter:
        return {"question": question, "answer": "Văn bản được hỏi chưa có trong corpus",
                "answer_mode": "no_source", "citations": [], "scope": metadata["package_id"],
                "retrieval_mode": mode, "search_strategy": strategy,
                "routed_sheet": None, "package_filter": None, "source_file_filter": None,
                "routing": routing}
    selected_package = package_filter or (routing["package"] if routing else None)
    selected_source = source_file_filter or (routing["source_file"] if routing else None)
    selected_role = (routing["source_role"] if routing and not source_file_filter else None)
    vector = jina_embed([question], "Query", metadata["model"], ollama_url)[0]
    sparse_vector = next(bm25_model(runtime).query_embed(question))
    selected_entries = load_entries(chunks_root, metadata["package_id"])
    table_chunk_id = unique_table_chunk(question, chunks_root, selected_entries, selected_source)
    db = qdrant_client(runtime, qdrant_url or metadata.get("qdrant_url"))
    try:
        found = []
        sheet = requested_sheet(question) if sheet_routing or (routing and routing["sheet_candidate"]) else None
        base_filter = payload_filter(selected_package, selected_source, source_role=selected_role)
        content_filter = payload_filter(selected_package, selected_source, sheet, selected_role)
        if mode in {"mixed", "profile"}:
            limit = min(3, top_k) if mode == "mixed" else top_k
            found.extend((point, "profile") for point in search_collection(
                db, metadata["profile_collection"], vector, sparse_vector,
                limit, strategy, base_filter))
        if mode in {"mixed", "content"}:
            content = search_collection(db, metadata["collection"], vector, sparse_vector,
                                        max(top_k * 4, 20), strategy, content_filter)
            if sheet and not content:
                content = search_collection(db, metadata["collection"], vector, sparse_vector,
                                            max(top_k * 4, 20), strategy, base_filter)
                sheet = None
            found.extend((point, "content") for point in content)
            if table_chunk_id:
                exact = search_collection(
                    db, metadata["collection"], vector, sparse_vector, 1, strategy,
                    payload_filter(selected_package, selected_source, chunk_id=table_chunk_id))
                if exact:
                    found = [(exact[0], "structured_table")] + [
                        item for item in found if item[0].payload["chunk_id"] != table_chunk_id]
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
            "retrieval_mode": mode, "search_strategy": strategy,
            "routed_sheet": sheet, "package_filter": package_filter,
            "source_file_filter": source_file_filter, "routing": routing}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["index", "ask", "evaluate"])
    parser.add_argument("--question")
    parser.add_argument("--package", default=PACKAGE)
    parser.add_argument("--all-packages", action="store_true", help="Index every source package")
    parser.add_argument("--source-file", action="append", help="Exact relative source file; repeat to index a review sample")
    parser.add_argument("--embedding-batch-size", type=int, default=4,
                        help="Maximum views per Ollama request; rejected batches are halved")
    parser.add_argument("--max-input-utf8-bytes", type=int, default=8192)
    parser.add_argument("--max-request-utf8-bytes", type=int, default=24576)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--deepseek-model", help="Opt in to cloud generation, e.g. deepseek-flash")
    parser.add_argument("--qdrant-url", help="Qdrant server URL; omitted uses local mode")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--retrieval-mode", choices=["mixed", "profile", "content"], default="content")
    parser.add_argument("--search-strategy", choices=["hybrid", "dense", "bm25"], default="hybrid")
    parser.add_argument("--sheet-routing", action="store_true",
                        help="Restrict content search to an explicitly named Excel sheet")
    parser.add_argument("--package-filter", help="Restrict retrieval to one source package")
    parser.add_argument("--source-file-filter", help="Restrict retrieval to one exact source path")
    parser.add_argument("--no-auto-route", action="store_true",
                        help="Disable conservative routing from explicit document identifiers")
    parser.add_argument("--chunks-dir", type=Path, default=Path("data/derived/chunks"))
    parser.add_argument("--runtime-dir", type=Path, default=Path("data/runtime/hybrid_baseline"))
    parser.add_argument("--evaluation", type=Path, default=Path("config/baseline-evaluation.sample.json"))
    args = parser.parse_args()
    if args.command == "index":
        result = index(args.chunks_dir, args.runtime_dir,
                       None if args.all_packages else args.package, args.model,
                       args.ollama_url, args.qdrant_url, args.embedding_batch_size,
                       args.source_file, args.max_input_utf8_bytes,
                       args.max_request_utf8_bytes)
    elif args.command == "ask":
        if not args.question:
            parser.error("--question is required")
        result = ask(args.question, args.chunks_dir, args.runtime_dir, args.top_k,
                     args.retrieval_mode, args.ollama_url,
                     args.qdrant_url, args.deepseek_model, args.search_strategy,
                     args.sheet_routing, args.package_filter, args.source_file_filter,
                     not args.no_auto_route)
    else:
        dataset = json.loads(args.evaluation.read_text(encoding="utf-8"))
        rows = []
        for item in dataset["questions"]:
            answer = ask(item["question"], args.chunks_dir, args.runtime_dir, args.top_k,
                         args.retrieval_mode, args.ollama_url,
                         args.qdrant_url, args.deepseek_model, args.search_strategy,
                         args.sheet_routing, args.package_filter, args.source_file_filter,
                         not args.no_auto_route)
            citations = answer["citations"]
            cited_numbers = [int(value) for value in re.findall(r"\[(\d+)\]", answer["answer"])]
            rows.append({"id": item["id"],
                         "question": item["question"],
                         "expected_answer": item.get("expected_answer"),
                         "hit_at_1": bool(citations and citations[0]["chunk_id"] in item["expected_chunk_ids"]),
                         "source_hit_at_1": bool(citations and citations[0]["source_file"] == item["expected_source_file"]),
                         "hit_at_k": any(c["chunk_id"] in item["expected_chunk_ids"] for c in citations),
                         "source_hit_at_k": any(c["source_file"] == item["expected_source_file"]
                                                for c in citations),
                         "retrieved_chunk_ids": [c["chunk_id"] for c in citations],
                         "cited_chunk_ids": [citations[number - 1]["chunk_id"]
                                             for number in cited_numbers if 1 <= number <= len(citations)],
                         "citation_numbers_valid": bool(cited_numbers) and all(
                             1 <= number <= len(citations) for number in cited_numbers),
                         "citations": [{"chunk_id": c["chunk_id"],
                                        "source_file": c["source_file"],
                                        "excerpt": c["excerpt"]} for c in citations],
                         "answer": answer["answer"]})
        result = {"questions": len(rows), "mode": args.retrieval_mode,
                  "strategy": args.search_strategy, "sheet_routing": args.sheet_routing,
                  "package_filter": args.package_filter,
                  "source_file_filter": args.source_file_filter,
                  "hit_at_1": sum(row["hit_at_1"] for row in rows),
                  "source_hit_at_1": sum(row["source_hit_at_1"] for row in rows),
                  "hit_at_k": sum(row["hit_at_k"] for row in rows),
                  "source_hit_at_k": sum(row["source_hit_at_k"] for row in rows), "results": rows}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
