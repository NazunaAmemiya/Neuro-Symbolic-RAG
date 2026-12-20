"""Conservative routing from explicit document and workbook identifiers."""

import re
import unicodedata


DOCUMENT_CODE = re.compile(r"(?<!\d)\d{1,3}/\d{4}/[a-z0-9-]+")
FORM_CODE = re.compile(r"\bmau\s+(?:so\s+)?0*(\d+(?:\.\d+)?[a-z])\b")
FILE_FORM_CODE = re.compile(r"(?<![a-z0-9])0*(\d+(?:\.\d+)?[a-z])(?![a-z0-9])")


def fold(value: str) -> str:
    value = value.replace("Đ", "D").replace("đ", "d")
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()


def package_code(package_id: str) -> str | None:
    parts = package_id.split("_", 2)
    if len(parts) != 3:
        return None
    return fold(f"{parts[0]}/{parts[1]}/{parts[2]}")


def route_query(question: str, entries: list[dict]) -> dict:
    """Use only unique, explicit references; leave ambiguous questions unfiltered."""
    text = fold(question)
    mentions = set(DOCUMENT_CODE.findall(text))
    if len(mentions) != 1:
        return {"package": None, "source_role": None, "source_file": None,
                "sheet_candidate": False, "missing_document": False}

    mentioned = next(iter(mentions))
    packages = {entry["package_id"] for entry in entries}
    matches = [package for package in packages if package_code(package) == mentioned]
    if len(matches) != 1:
        return {"package": None, "source_role": None, "source_file": None,
                "sheet_candidate": False, "missing_document": True}

    package = matches[0]
    source_role = None
    source_file = None
    sheet_candidate = False
    if re.search(r"\b(?:theo|tai)\s+(?:khoan\s+\d+\s+)?dieu\s+\d+", text):
        source_role = "primary_legal_document"
    elif ("tep bang bieu" in text or "trang tinh" in text or "workbook" in text):
        workbooks = [entry["source_file"] for entry in entries
                     if entry["package_id"] == package and entry["source_role"] == "form_workbook"]
        if len(workbooks) == 1:
            source_file = workbooks[0]
            sheet_candidate = True
    else:
        form_codes = set(FORM_CODE.findall(text))
        if len(form_codes) == 1:
            code = next(iter(form_codes))
            forms = [entry["source_file"] for entry in entries
                     if entry["package_id"] == package
                     and entry["source_role"] == "form_document"
                     and code in FILE_FORM_CODE.findall(
                         fold(entry["source_file"].rsplit("/", 1)[-1]))]
            if len(forms) == 1:
                source_file = forms[0]
    return {"package": package, "source_role": source_role,
            "source_file": source_file, "sheet_candidate": sheet_candidate,
            "missing_document": False}
