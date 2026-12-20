"""Conservative question grounding against a scoped Neo4j structural graph."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

_DOCUMENT = re.compile(r"\b(\d{1,3})[/_](\d{4})[/_](TT|NĐ|ND)[-_/]([A-ZĐa-zđ-]+)\b", re.IGNORECASE)
_FORM = re.compile(r"\bMẫu\s*(?:số\s*)?(\d+(?:\.\d+)?[A-Z]?)\b", re.IGNORECASE)
_ARTICLE = re.compile(r"\bĐiều\s+(\d+)\b", re.IGNORECASE)


def _fold(value: str) -> str:
    return unicodedata.normalize("NFKD", value.replace("Đ", "D").replace("đ", "d")) \
        .encode("ascii", "ignore").decode().casefold()


def _document_key(match) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold("".join(match.groups())))


def ground_question(driver, question: str) -> dict:
    document_mentions = {_document_key(match) for match in _DOCUMENT.finditer(question)}
    form_mentions = {match.group(1).upper() for match in _FORM.finditer(question)}
    article_mentions = {match.group(1) for match in _ARTICLE.finditer(question)}
    with driver.session(database="neo4j") as session:
        records = [dict(record) for record in session.run("""
            MATCH (n:KgNode)
            WHERE n.kind IN ['document', 'attachment_file', 'article']
            RETURN n.id AS id, n.kind AS kind, n.label AS label,
                   n.title AS title, n.package_id AS package_id,
                   n.source_file AS source_file
        """)]
    packages = {row["package_id"] for row in records if row["kind"] == "document"}
    present_document_keys = {re.sub(r"[^a-z0-9]", "", _fold(package))
                             for package in packages}
    selected_packages = {package for package in packages
                         if re.sub(r"[^a-z0-9]", "", _fold(package)) in document_mentions}
    if document_mentions - present_document_keys:
        return {"status": "not_in_corpus", "candidates": [], "mentions": sorted(document_mentions)}
    candidates = []
    matched_forms = set()
    matched_articles = set()
    for row in records:
        if selected_packages and row["package_id"] not in selected_packages:
            continue
        if row["kind"] == "document" and selected_packages:
            candidates.append(row)
        elif row["kind"] == "attachment_file":
            stem = _fold(Path(row["source_file"]).stem)
            codes = {code for code in form_mentions
                     if re.search(rf"\b(?:mau\s*(?:so\s*)?)?{re.escape(_fold(code))}\b",
                                  stem)}
            if codes:
                candidates.append(row)
                matched_forms.update(codes)
        elif row["kind"] == "article" and row["label"] in article_mentions:
            candidates.append(row)
            matched_articles.add(row["label"])
    form_candidates = [row for row in candidates if row["kind"] == "attachment_file"]
    if form_mentions - matched_forms or article_mentions - matched_articles:
        status = "no_match"
    elif len(form_candidates) > 1 and not selected_packages:
        status = "ambiguous"
    else:
        status = "matched" if candidates else "no_match"
    return {"status": status, "candidates": candidates,
            "mentions": {"documents": sorted(document_mentions), "forms": sorted(form_mentions),
                         "articles": sorted(article_mentions)}}
