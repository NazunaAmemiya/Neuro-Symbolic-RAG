"""Load the exact prepared snapshot; chunking never re-extracts Office files."""

import json
from dataclasses import fields
from pathlib import Path

from .models import (
    BlockKind,
    DocumentBlock,
    ExtractionReport,
    IngestionIssue,
    InlineSpan,
    IssueSeverity,
    SourceDocument,
    SourceFormat,
    SourceRole,
    TableCell,
    TableCellContent,
    TableData,
)


def load_prepared(root: Path, item: dict) -> SourceDocument:
    folder = root / item["artifact_dir"]
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    extraction = dict(report.get("extraction", {}))
    extraction["issues"] = [
        IngestionIssue(**{**issue, "severity": IssueSeverity(issue["severity"])})
        for issue in report.get("issues", extraction.get("issues", []))
    ]
    blocks = []
    for line in (folder / "blocks.jsonl").read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        value = json.loads(line)
        value["kind"] = BlockKind(value["kind"])
        value["spans"] = [InlineSpan(**span) for span in value.get("spans", [])]
        if value.get("table"):
            value["table"] = _table(value["table"])
        blocks.append(DocumentBlock(**value))
    return SourceDocument(
        document_id=item["document_id"], source_file=item["source_file"], blocks=blocks,
        source_relative_path=item["source_file"], package_id=item["package_id"],
        parent_document_id=item["parent_document_id"],
        source_role=SourceRole(item["source_role"]),
        source_format=SourceFormat(item["source_format"]),
        footnotes=report.get("footnotes", {}), metadata=report.get("metadata", {}),
        report=ExtractionReport(**extraction),
    )


def _table(value: dict) -> TableData:
    cells = []
    allowed = {field.name for field in fields(TableCell)}
    for raw in value["cells"]:
        unknown = set(raw) - allowed
        if unknown:
            raise ValueError(f"Unsupported prepared table schema: {sorted(unknown)}; update the loader before chunking.")
        cell = {key: val for key, val in raw.items() if key in allowed}
        cell["spans"] = [InlineSpan(**span) for span in cell.get("spans", [])]
        cell["nested_tables"] = [_table(table) for table in cell.get("nested_tables", [])]
        cell["content"] = [TableCellContent(**part) for part in cell.get("content", [])]
        cells.append(TableCell(**cell))
    return TableData(**{**value, "cells": cells})
