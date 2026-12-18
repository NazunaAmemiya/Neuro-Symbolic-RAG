"""Document administrative metadata, including carefully scoped validity records."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path


def normalized_document_number(value: str) -> str:
    value = value.replace("Đ", "D").replace("đ", "d")
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", folded.casefold())


def load_validity_registry(path: Path | None) -> dict[str, dict]:
    if path is None or not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    registry = {}
    for record in data.get("records", []):
        key = normalized_document_number(record["document_number"])
        if key in registry:
            raise ValueError(f"Duplicate validity record for {record['document_number']}")
        registry[key] = record
    return registry


def document_admin(package_id: str | None, registry: dict[str, dict]) -> dict:
    key = normalized_document_number(package_id or "")
    record = registry.get(key)
    if record is None:
        return {"validity": {"status": "unknown", "source": "registry_not_matched"}}
    return {
        "doc_name": record.get("document_title"),
        "doc_number": record.get("document_number"),
        "issue_date": record.get("issue_date"),
        "effective_date": record.get("effective_date"),
        "expiry_date": record.get("expiry_date"),
        "validity": {
            "status": record["status"],
            "scope_level": record["status_scope"]["level"],
            "affected_provisions": record["status_scope"]["provisions"],
            "scope_resolution": record["status_scope"]["resolution"],
        },
        "evidence_note": record.get("evidence_note"),
        "source_reference": record.get("source_reference"),
        "review": record.get("review"),
    }
