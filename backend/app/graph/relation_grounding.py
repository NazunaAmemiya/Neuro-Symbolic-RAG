"""Map an explicitly requested relationship to reviewed graph edges or paths."""

from __future__ import annotations

import re
import unicodedata

from .grounding import _DOCUMENT, _document_key, ground_question


def _fold(value: str) -> str:
    value = value.replace("Đ", "D").replace("đ", "d")
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()


_LEGAL_PATTERNS = {
    "BAI_BO": re.compile(r"\bbai\s+bo\b"),
    "THAY_THE": re.compile(r"\bthay\s+the\b"),
    "SUA_DOI_BO_SUNG": re.compile(r"\b(?:sua\s+doi|bo\s+sung)\b"),
    "VIEN_DAN": re.compile(r"\b(?:vien\s+dan|dan\s+chieu)\b"),
}
_STRUCTURAL_TARGET = re.compile(
    r"\b(?:thuoc|nam\s+trong)\s+(?:(?:ve|cua)\s+)?"
    r"(?:dieu|chuong|phan|muc|van\s+ban|thong\s+tu|nghi\s+dinh|luat|goi\s+nguon)\b"
)
_STRUCTURAL_FORWARD = re.compile(r"\b(?:chua|bao\s+gom|gom)\s+(?:dieu|mau)\b")
_ATTACHMENT = re.compile(r"\b(?:ban\s+hanh\s+kem|dinh\s+kem|kem\s+theo)\b")


def requested_relation(question: str, candidates: list[dict]) -> dict:
    """Parse relation intent; it never asserts that a legal edge exists."""
    text = _fold(question)
    legal = [kind for kind, pattern in _LEGAL_PATTERNS.items() if pattern.search(text)]
    if len(legal) > 1:
        return {"status": "ambiguous_relation", "type": None, "direction": None}
    if legal:
        if re.search(r"\bbi\s+(?:bai\s+bo|thay\s+the|sua\s+doi)\s+boi\b", text):
            return {"status": "unsupported_direction", "type": legal[0], "direction": None}
        return {"status": "identified", "type": legal[0], "direction": "outgoing"}
    has_form = any(row["kind"] == "attachment_file" for row in candidates)
    has_article = any(row["kind"] == "article" for row in candidates)
    if has_form and (_STRUCTURAL_TARGET.search(text) or _ATTACHMENT.search(text)
                     or _STRUCTURAL_FORWARD.search(text)):
        if has_article:
            return {"status": "ambiguous_relation", "type": None, "direction": None}
        return {"status": "identified", "type": "ATTACHED_TO", "direction": "outgoing"}
    if has_article and (_STRUCTURAL_TARGET.search(text) or _STRUCTURAL_FORWARD.search(text)):
        return {"status": "identified", "type": "CONTAINS", "direction": "incoming"}
    return {"status": "no_relation_mention", "type": None, "direction": None}


def ground_relation(driver, question: str) -> dict:
    entities = ground_question(driver, question)
    result = {"entity_grounding": entities, "relation_intent": None, "status": None,
              "matched_paths": [], "claim_scope": None}
    if entities["status"] != "matched":
        result["status"] = entities["status"]
        return result
    intent = requested_relation(question, entities["candidates"])
    result["relation_intent"] = intent
    if intent["status"] != "identified":
        result["status"] = intent["status"]
        return result
    relation = intent["type"]
    result["claim_scope"] = ("source_package_association_only" if relation == "ATTACHED_TO"
                             else "source_structure" if relation == "CONTAINS"
                             else "reviewed_legal_relation_only")
    ids = [row["id"] for row in entities["candidates"]]
    form_ids = [row["id"] for row in entities["candidates"]
                if row["kind"] == "attachment_file"]
    article_ids = [row["id"] for row in entities["candidates"]
                   if row["kind"] == "article"]
    document_ids = [row["id"] for row in entities["candidates"]
                    if row["kind"] == "document"]
    with driver.session(database="neo4j") as session:
        if relation == "ATTACHED_TO":
            records = session.run("""
                MATCH (a:KgNode)-[r:ATTACHED_TO]->(b:KgNode)
                WHERE a.id IN $forms AND (size($documents) = 0 OR b.id IN $documents)
                RETURN a.id AS from_id, b.id AS to_id, type(r) AS type,
                       r.basis AS basis, [] AS intermediate_ids
            """, forms=form_ids, documents=document_ids)
        elif relation == "CONTAINS":
            target_match = re.search(
                r"\b(?:thuoc|nam\s+trong)\s+(?:(?:ve|cua)\s+)?"
                r"(dieu|chuong|phan|muc|van\s+ban|thong\s+tu|nghi\s+dinh|luat|goi\s+nguon)\b",
                _fold(question),
            )
            kind_map = {"dieu": "article", "chuong": "chapter", "phan": "part",
                        "muc": "section", "van ban": "document", "thong tu": "document",
                        "nghi dinh": "document", "luat": "document",
                        "goi nguon": "document"}
            target_kind = (kind_map[target_match.group(1)] if target_match else
                           "document" if document_ids else None)
            records = session.run("""
                MATCH path = (a:KgNode)-[:CONTAINS*1..6]->(b:KgNode)
                WHERE b.id IN $articles
                  AND ($target_kind IS NULL AND length(path) = 1
                       OR a.kind = $target_kind)
                  AND (size($documents) = 0 OR
                       EXISTS { MATCH (doc:KgNode)-[:CONTAINS*1..6]->(b)
                                WHERE doc.id IN $documents })
                RETURN a.id AS from_id, b.id AS to_id, 'CONTAINS' AS type,
                       'source_structure' AS basis,
                       [node IN nodes(path)[1..-1] | node.id] AS intermediate_ids
            """, articles=article_ids, target_kind=target_kind, documents=document_ids)
        else:
            # Legal relation types are fixed in the query, not interpolated
            # from user text. Only reviewed edges may ground legal claims.
            form_mentions = list(re.finditer(
                r"\bmau\s*(?:so\s*)?(\d+(?:\.\d+)?[a-z]?)\b", _fold(question)))
            if len(form_mentions) >= 2:
                def form_ids(code):
                    return [row["id"] for row in entities["candidates"]
                            if row["kind"] == "attachment_file" and
                            re.search(rf"\bmau\s*(?:so\s*)?{re.escape(code)}\b",
                                      _fold(row["source_file"]))]
                source_ids = form_ids(form_mentions[0].group(1))
                target_ids = form_ids(form_mentions[1].group(1))
                if not source_ids or not target_ids:
                    result["status"] = "no_match"
                    return result
            elif len(document_mentions := list(_DOCUMENT.finditer(question))) >= 2:
                def document_ids(key):
                    return [row["id"] for row in entities["candidates"]
                            if row["kind"] == "document" and
                            re.sub(r"[^a-z0-9]", "", _fold(row["package_id"])) == key]
                source_ids = document_ids(_document_key(document_mentions[0]))
                target_ids = document_ids(_document_key(document_mentions[1]))
                if not source_ids or not target_ids:
                    result["status"] = "no_match"
                    return result
            else:
                source_ids, target_ids = ids, []
            records = session.run("""
                MATCH (a:KgNode)-[r]->(b:KgNode)
                WHERE a.id IN $sources AND (size($targets) = 0 OR b.id IN $targets)
                  AND type(r) = $relation
                  AND r.reviewed = true AND r.evidence_chunk_id IS NOT NULL
                RETURN a.id AS from_id, b.id AS to_id, type(r) AS type,
                       r.evidence_chunk_id AS evidence_chunk_id,
                       r.reviewed AS reviewed, [] AS intermediate_ids
            """, sources=source_ids, targets=target_ids, relation=relation)
        result["matched_paths"] = [dict(record) for record in records]
    if not result["matched_paths"]:
        result["status"] = "no_reviewed_relation" if relation in _LEGAL_PATTERNS else "no_edge"
    elif len(result["matched_paths"]) > 1:
        result["status"] = "ambiguous_relation"
    else:
        result["status"] = "matched"
    return result
