"""Convert curated VBPL workbook rows to a provenance-preserving JSON file."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
INPUTS = (
    ROOT / "data" / "reference" / "legal_status" / "vbpl 1-15.xlsx",
    ROOT / "data" / "reference" / "legal_status" / "vbpl 16-31.xlsm",
)
OUTPUT = ROOT / "data" / "derived" / "legal_status" / "vbpl_status.json"
HEADERS = ("STT", "Số hiệu", "Văn bản", "Trạng thái", "Ngày ban hành", "Ngày hiệu lực", "Ngày hết hiệu lực")
STATUS_MAP = {
    "Còn hiệu lực": "in_force",
    "Hết hiệu lực một phần": "partially_in_force",
    "Hết hiệu lực toàn bộ": "repealed",
}


def date_value(value, number_format: str = ""):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        # The manually reviewed workbook displays this legacy style as d/m/yyyy.
        # Its style tokens make openpyxl decode day/month in the opposite order.
        if number_format.casefold() == "mm-dd-yy" and value.day <= 12 and value.month <= 12:
            return date(value.year, value.day, value.month).isoformat()
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(text, fmt).date().isoformat()
            except ValueError:
                pass
    return None


def main():
    records = []
    source_files = []
    for path in INPUTS:
        if not path.exists():
            raise FileNotFoundError(path)
        workbook = load_workbook(path, data_only=True, read_only=True,
                                 keep_vba=path.suffix.casefold() == ".xlsm")
        source_files.append(path.name)
        grounds = {}
        if "Căn cứ & nguồn" in workbook.sheetnames:
            for row in workbook["Căn cứ & nguồn"].iter_rows(min_row=2, values_only=True):
                if row[1]:
                    grounds[str(row[1]).strip()] = {
                        "note": row[2], "source_reference": row[3],
                        "source_sheet": "Căn cứ & nguồn",
                    }
        sheet = workbook["Văn bản 1-15"] if "Văn bản 1-15" in workbook.sheetnames else workbook.worksheets[0]
        headers = tuple(cell.value for cell in next(sheet.iter_rows(min_row=1, max_row=1)))
        if headers[:len(HEADERS)] != HEADERS:
            raise ValueError(f"Unexpected columns in {path.name}: {headers}")
        for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            values = list(row[:7])
            if not any(value is not None for value in values):
                continue
            ordinal, number, title, status, issue, effective, expiry = values
            if not number or not status:
                raise ValueError(f"Missing document number or status: {path.name}, row {row_number}")
            status = str(status).strip()
            if status not in STATUS_MAP:
                raise ValueError(f"Unknown status {status!r}: {path.name}, row {row_number}")
            issue_date = date_value(issue, sheet.cell(row_number, 5).number_format)
            effective_date = date_value(effective, sheet.cell(row_number, 6).number_format)
            expiry_date = date_value(expiry, sheet.cell(row_number, 7).number_format)
            date_flags = []
            if issue_date and effective_date and effective_date < issue_date:
                date_flags.append("effective_date_precedes_issue_date_review_source")
            if effective_date and expiry_date and expiry_date < effective_date:
                date_flags.append("expiry_date_precedes_effective_date_review_source")
            record = {
                "document_number": str(number).strip(),
                "document_title": str(title).strip() if title else None,
                "status": STATUS_MAP[status],
                "status_label_source": status,
                "issue_date": issue_date,
                "effective_date": effective_date,
                "expiry_date": expiry_date,
                "source_date_values": {"issue_date": str(issue) if issue is not None else None,
                                       "effective_date": str(effective) if effective is not None else None,
                                       "expiry_date": str(expiry) if expiry is not None else None},
                "date_review_flags": date_flags,
                "status_scope": {
                    "level": "document" if status != "Hết hiệu lực một phần" else "provision",
                    "provisions": None if status == "Hết hiệu lực một phần" else [],
                    "resolution": "unresolved" if status == "Hết hiệu lực một phần" else "not_applicable",
                },
                "successor_or_repealing_documents": [],
                "review": {"source_asserted_human_validated": True,
                           "scope_validated": status != "Hết hiệu lực một phần"},
                "provenance": {
                    "workbook": path.name, "sheet": sheet.title, "row": row_number,
                    "ordinal": int(ordinal) if ordinal is not None else None,
                },
            }
            evidence = grounds.get(str(number).strip())
            if evidence:
                record["evidence_note"] = evidence["note"]
                record["source_reference"] = evidence["source_reference"]
                record["evidence_sheet"] = evidence["source_sheet"]
            records.append(record)
        workbook.close()

    records.sort(key=lambda item: item["provenance"]["ordinal"] or 0)
    payload = {
        "schema_version": 1,
        "dataset": "curated_vbpl_status",
        "status_as_of": None,
        "source_files": source_files,
        "record_count": len(records),
        "status_semantics": {
            "in_force": "Còn hiệu lực",
            "partially_in_force": "Hết hiệu lực một phần; provisions chưa có trong workbook",
            "repealed": "Hết hiệu lực toàn bộ",
        },
        "records": records,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(OUTPUT), "records": len(records),
                      "partial": sum(r["status"] == "partially_in_force" for r in records),
                      "partial_scope_unresolved": sum(r["status_scope"]["resolution"] == "unresolved" for r in records)},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
