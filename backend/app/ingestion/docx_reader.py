from __future__ import annotations

import posixpath
import re
import struct
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from lxml import etree

from .formula_ocr import FormulaOCR
from .formula_reviews import FormulaReviewIndex
from .models import (
    AssetKind,
    BlockKind,
    DocumentBlock,
    EmbeddedAsset,
    ExtractionReport,
    IngestionIssue,
    InlineSpan,
    IssueSeverity,
    SourceDocument,
    TableCell,
    TableCellContent,
    TableData,
    stable_id,
)
from .omml import (
    INLINE_MATH_OPERATORS,
    MATH_NS,
    inline_math_component,
    math_hash,
    math_id,
    math_marker,
    to_latex,
)

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "m": MATH_NS,
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "o": "urn:schemas-microsoft-com:office:office",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "v": "urn:schemas-microsoft-com:vml",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
}


def _q(prefix: str, local: str) -> str:
    return f"{{{NS[prefix]}}}{local}"


_FORMULA_CUE = re.compile(
    r"\b(công\s*thức|được\s+xác\s+định\s+như\s+sau|tính\s+theo)\b", re.IGNORECASE
)
_OMML_MARKER = re.compile(r"\[CÔNG THỨC OMML: [0-9a-f]+\]")
_SUSPICIOUS_OPERATOR = re.compile(r"\b[A-Za-z]\s+[²³]\s*\d")


def _has_formula_cue(text: str) -> bool:
    return bool(_FORMULA_CUE.search(_OMML_MARKER.sub("", text)))


def extract_docx(
    path: Path,
    *,
    formula_ocr: FormulaOCR | None = None,
    formula_reviews: FormulaReviewIndex | None = None,
    review_source_hash: str | None = None,
) -> SourceDocument:
    """Read DOCX OOXML without flattening tables, media, footnotes, or run semantics."""

    source_bytes = path.read_bytes()
    source_hash = sha256(source_bytes).hexdigest()
    formula_review_source_hash = review_source_hash or source_hash
    document_id = stable_id("document", path.name, source_hash)
    report = ExtractionReport()
    blocks: list[DocumentBlock] = []
    assets: list[EmbeddedAsset] = []

    with ZipFile(BytesIO(source_bytes)) as package:
        document_xml = etree.fromstring(package.read("word/document.xml"))
        relationships = _relationships(package, "word/_rels/document.xml.rels")
        content_types = _content_types(package)
        footnotes = _footnotes(package)
        body = document_xml.find("w:body", namespaces=NS)
        if body is None:
            raise ValueError(f"DOCX has no document body: {path.name}")

        order = 0
        previous_text = ""
        formula_budget = 0
        asset_keys: dict[tuple[str, AssetKind], EmbeddedAsset] = {}

        for body_index, element in enumerate(body, start=1):
            if element.tag == _q("w", "sectPr"):
                continue
            if element.tag == _q("w", "p"):
                report.paragraph_count += 1
                text, spans, footnote_ids = _paragraph_content(element)
                style_name = _paragraph_style(element)
                media = _media_descriptors(element)
                if _has_formula_cue(text):
                    formula_budget = 6

                order += 1
                paragraph_block_id = stable_id(document_id, "paragraph", str(body_index))
                if text or footnote_ids or not media:
                    blocks.append(
                        DocumentBlock(
                            block_id=paragraph_block_id,
                            kind=BlockKind.PARAGRAPH,
                            order=order,
                            text=text,
                            locator=f"word/document.xml#body[{body_index}]/p",
                            spans=spans,
                            footnote_ids=footnote_ids,
                            style_name=style_name,
                            is_bold=_is_bold_paragraph(spans),
                        )
                    )
                report.footnote_reference_count += len(footnote_ids)
                report.superscript_span_count += sum(span.superscript for span in spans)
                report.subscript_span_count += sum(span.subscript for span in spans)

                context = f"{previous_text}\n{text}".strip()
                media_blocks, new_assets = _materialize_media(
                    package=package,
                    descriptors=media,
                    relationships=relationships,
                    content_types=content_types,
                    document_id=document_id,
                    body_index=body_index,
                    start_order=order,
                    formula_candidate=_has_formula_cue(context) or formula_budget > 0,
                    report=report,
                    asset_keys=asset_keys,
                    formula_ocr=formula_ocr,
                    formula_reviews=formula_reviews,
                    source_hash=formula_review_source_hash,
                )
                blocks.extend(media_blocks)
                assets.extend(new_assets)
                order += len(media_blocks)
                math_blocks = _omml_blocks(
                    element,
                    document_id,
                    body_index,
                    order,
                    report,
                    formula_review_source_hash,
                    formula_reviews,
                )
                blocks.extend(math_blocks)
                order += len(math_blocks)
                reviewed_paragraph = _reviewed_paragraph_formula(
                    element,
                    document_id,
                    body_index,
                    order + 1,
                    report,
                    formula_review_source_hash,
                    formula_reviews,
                )
                if reviewed_paragraph is not None:
                    blocks.append(reviewed_paragraph)
                    order += 1
                if media_blocks and formula_budget:
                    formula_budget -= 1
                elif text and not _has_formula_cue(text):
                    formula_budget = 0
                if text:
                    previous_text = text

                if _SUSPICIOUS_OPERATOR.search(text):
                    report.issues.append(
                        IngestionIssue(
                            code="suspicious_source_operator",
                            severity=IssueSeverity.WARNING,
                            message=(
                                "DOCX source contains a superscript digit where a mathematical "
                                "operator may have been intended; preserved without correction."
                            ),
                            locator=f"word/document.xml#body[{body_index}]/p",
                            block_id=paragraph_block_id,
                        )
                    )
            elif element.tag == _q("w", "tbl"):
                report.table_count += 1
                table = _table_data(element, report)
                order += 1
                table_block = DocumentBlock(
                    block_id=stable_id(document_id, "table", str(body_index)),
                    kind=BlockKind.TABLE,
                    order=order,
                    text=table.as_text(),
                    locator=f"word/document.xml#body[{body_index}]/tbl",
                    table=table,
                    footnote_ids=table.footnote_ids,
                )
                blocks.append(table_block)
                media_blocks, new_assets = _materialize_media(
                    package=package,
                    descriptors=_media_descriptors(element),
                    relationships=relationships,
                    content_types=content_types,
                    document_id=document_id,
                    body_index=body_index,
                    start_order=order,
                    formula_candidate=_has_formula_cue(previous_text),
                    report=report,
                    asset_keys=asset_keys,
                    formula_ocr=formula_ocr,
                    formula_reviews=formula_reviews,
                    source_hash=formula_review_source_hash,
                )
                table_block.asset_ids.extend(
                    asset_id for block in media_blocks for asset_id in block.asset_ids
                )
                _link_table_media(table, media_blocks)
                blocks.extend(media_blocks)
                assets.extend(new_assets)
                order += len(media_blocks)
                math_blocks = _omml_blocks(
                    element,
                    document_id,
                    body_index,
                    order,
                    report,
                    formula_review_source_hash,
                    formula_reviews,
                )
                blocks.extend(math_blocks)
                order += len(math_blocks)
                previous_text = table.as_text()

    return SourceDocument(
        document_id=document_id,
        source_file=path.name,
        blocks=blocks,
        assets=assets,
        footnotes=footnotes,
        report=report,
    )


def _relationships(package: ZipFile, rels_path: str) -> dict[str, tuple[str, str | None]]:
    root = etree.fromstring(package.read(rels_path))
    result: dict[str, tuple[str, str | None]] = {}
    for relationship in root.findall("pr:Relationship", namespaces=NS):
        rel_id = relationship.get("Id")
        target = relationship.get("Target")
        if not rel_id or not target or relationship.get("TargetMode") == "External":
            continue
        package_path = posixpath.normpath(posixpath.join("word", target))
        result[rel_id] = (package_path, relationship.get("Type"))
    return result


def _content_types(package: ZipFile) -> dict[str, str]:
    root = etree.fromstring(package.read("[Content_Types].xml"))
    defaults = {
        item.get("Extension", "").casefold(): item.get("ContentType", "")
        for item in root.findall("ct:Default", namespaces=NS)
    }
    overrides = {
        item.get("PartName", "").lstrip("/"): item.get("ContentType", "")
        for item in root.findall("ct:Override", namespaces=NS)
    }
    result = dict(overrides)
    for name in package.namelist():
        result.setdefault(name, defaults.get(PurePosixPath(name).suffix.lstrip(".").casefold(), ""))
    return result


def _footnotes(package: ZipFile) -> dict[str, str]:
    if "word/footnotes.xml" not in package.namelist():
        return {}
    root = etree.fromstring(package.read("word/footnotes.xml"))
    result: dict[str, str] = {}
    for note in root.findall("w:footnote", namespaces=NS):
        note_id = note.get(_q("w", "id"))
        if note_id is None or note_id.startswith("-"):
            continue
        paragraphs = [_paragraph_content(p)[0] for p in note.findall("w:p", namespaces=NS)]
        result[note_id] = "\n".join(text for text in paragraphs if text).strip()
    return result


def _paragraph_content(element: etree._Element) -> tuple[str, list[InlineSpan], list[str]]:
    spans: list[InlineSpan] = []
    footnotes: list[str] = []
    pieces: list[str] = []
    for run in element.iter():
        if run.tag == _q("m", "oMath"):
            component = inline_math_component(run)
            value = component or math_marker(run)
            spans.append(InlineSpan(text=value))
            pieces.append(value)
            continue
        if run.tag != _q("w", "r"):
            continue
        run_properties = run.find("w:rPr", namespaces=NS)
        bold = _on(run_properties, "b")
        italic = _on(run_properties, "i")
        vertical = None
        if run_properties is not None:
            vertical_element = run_properties.find("w:vertAlign", namespaces=NS)
            if vertical_element is not None:
                vertical = vertical_element.get(_q("w", "val"))
        run_pieces: list[str] = []
        for child in run.iterchildren():
            if child.tag == _q("w", "t"):
                run_pieces.append(child.text or "")
            elif child.tag == _q("w", "tab"):
                run_pieces.append("\t")
            elif child.tag in {_q("w", "br"), _q("w", "cr")}:
                run_pieces.append("\n")
            elif child.tag == _q("w", "footnoteReference"):
                note_id = child.get(_q("w", "id"), "")
                if note_id:
                    footnotes.append(note_id)
                    run_pieces.append(f"[^{note_id}]")
        run_text = "".join(run_pieces)
        image_component = None
        if not run_text and run.find(".//v:textbox", namespaces=NS) is None:
            image_component = _equation_image_component(run)
            run_text = image_component or ""
        if image_component and pieces and pieces[-1] == image_component:
            continue
        if run_text:
            spans.append(
                InlineSpan(
                    text=run_text,
                    bold=bold,
                    italic=italic,
                    superscript=vertical == "superscript",
                    subscript=vertical == "subscript",
                )
            )
            pieces.append(run_text)
    if element.find(".//mc:AlternateContent", namespaces=NS) is not None:
        pieces = _collapse_duplicate_halves(pieces)
        spans = _collapse_duplicate_halves(spans)
    return "".join(pieces), spans, footnotes


def _collapse_duplicate_halves(values: list) -> list:
    midpoint = len(values) // 2
    if midpoint and len(values) % 2 == 0 and values[:midpoint] == values[midpoint:]:
        return values[:midpoint]
    return values


def _omml_blocks(
    element: etree._Element,
    document_id: str,
    body_index: int,
    start_order: int,
    report: ExtractionReport,
    source_hash: str,
    formula_reviews: FormulaReviewIndex | None,
) -> list[DocumentBlock]:
    result: list[DocumentBlock] = []
    for index, math in enumerate(element.iter(_q("m", "oMath")), start=1):
        if inline_math_component(math):
            report.formula_inline_component_count += 1
            continue
        marker = math_marker(math)
        content_hash = math_hash(math)
        review = formula_reviews.get(source_hash, content_hash) if formula_reviews else None
        locator = f"word/document.xml#body[{body_index}]//m:oMath[{index}]"
        block = DocumentBlock(
            block_id=stable_id(document_id, "omml", str(body_index), str(index)),
            kind=BlockKind.FORMULA,
            order=start_order + index,
            text=f"{marker}\n{review.latex}" if review else marker,
            locator=locator,
            metadata={
                "source_type": "omml",
                "formula_id": math_id(math),
                "content_sha256": content_hash,
                "candidate_latex": to_latex(math),
                "reviewed_latex": review.latex if review else None,
                "reviewer": review.reviewer if review else None,
                "review_status": "reviewed_visual" if review else "unverified",
                "omml_xml": etree.tostring(math, encoding="unicode"),
            },
        )
        result.append(block)
        report.formula_omml_count += 1
        if review:
            report.formula_reviewed_count += 1
        else:
            report.issues.append(
                IngestionIssue(
                    code="omml_formula_requires_review",
                    severity=IssueSeverity.WARNING,
                    message="OMML equation was preserved and transcribed as an unverified candidate.",
                    locator=locator,
                    block_id=block.block_id,
                )
            )
    return result


def _reviewed_paragraph_formula(
    element: etree._Element,
    document_id: str,
    body_index: int,
    order: int,
    report: ExtractionReport,
    source_hash: str,
    formula_reviews: FormulaReviewIndex | None,
) -> DocumentBlock | None:
    if formula_reviews is None:
        return None
    content_hash = sha256(etree.tostring(element, method="c14n")).hexdigest()
    review = formula_reviews.get(source_hash, content_hash)
    if review is None:
        return None
    report.formula_reviewed_count += 1
    report.formula_reviewed_paragraph_count += 1
    return DocumentBlock(
        block_id=stable_id(document_id, "reviewed-paragraph-formula", str(body_index)),
        kind=BlockKind.FORMULA,
        order=order,
        text=f"[CÔNG THỨC TRONG BỐ CỤC WORD]\n{review.latex}",
        locator=f"word/document.xml#body[{body_index}]/p",
        metadata={
            "source_type": "reviewed_paragraph",
            "content_sha256": content_hash,
            "reviewed_latex": review.latex,
            "reviewer": review.reviewer,
            "review_status": "reviewed_visual",
        },
    )


def _on(properties: etree._Element | None, local_name: str) -> bool:
    if properties is None:
        return False
    element = properties.find(f"w:{local_name}", namespaces=NS)
    if element is None:
        return False
    return element.get(_q("w", "val"), "true").casefold() not in {"false", "0", "off"}


def _paragraph_style(element: etree._Element) -> str | None:
    style = element.find("w:pPr/w:pStyle", namespaces=NS)
    return style.get(_q("w", "val")) if style is not None else None


def _is_bold_paragraph(spans: list[InlineSpan]) -> bool:
    visible = [span for span in spans if span.text.strip()]
    return bool(visible) and all(span.bold for span in visible)


def _media_descriptors(element: etree._Element) -> list[dict[str, str]]:
    descriptors: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for descendant in element.iter():
        if descendant.tag == _q("a", "blip"):
            rel_id = descendant.get(_q("r", "embed"))
            descriptor = {"relationship_id": rel_id or "", "type": "image"}
        elif descendant.tag == _q("v", "imagedata"):
            rel_id = descendant.get(_q("r", "id"))
            descriptor = {"relationship_id": rel_id or "", "type": "image"}
            component = _equation_image_component(descendant)
            if component:
                descriptor["inline_math_component"] = component
        elif descendant.tag == _q("o", "OLEObject"):
            rel_id = descendant.get(_q("r", "id"))
            descriptor = {
                "relationship_id": rel_id or "",
                "type": "ole",
                "prog_id": descendant.get("ProgID", ""),
                "draw_aspect": descendant.get("DrawAspect", ""),
            }
        else:
            continue
        key = (descriptor["relationship_id"], descriptor["type"])
        if descriptor["relationship_id"] and key not in seen:
            descriptors.append(descriptor)
            seen.add(key)
    return descriptors


def _materialize_media(
    *,
    package: ZipFile,
    descriptors: list[dict[str, str]],
    relationships: dict[str, tuple[str, str | None]],
    content_types: dict[str, str],
    document_id: str,
    body_index: int,
    start_order: int,
    formula_candidate: bool,
    report: ExtractionReport,
    asset_keys: dict[tuple[str, AssetKind], EmbeddedAsset],
    formula_ocr: FormulaOCR | None,
    formula_reviews: FormulaReviewIndex | None,
    source_hash: str,
) -> tuple[list[DocumentBlock], list[EmbeddedAsset]]:
    blocks: list[DocumentBlock] = []
    new_assets: list[EmbeddedAsset] = []
    for offset, descriptor in enumerate(descriptors, start=1):
        rel_id = descriptor["relationship_id"]
        relationship = relationships.get(rel_id)
        if relationship is None:
            report.issues.append(
                IngestionIssue(
                    code="missing_relationship",
                    severity=IssueSeverity.ERROR,
                    message=f"Relationship {rel_id} cannot be resolved.",
                    locator=f"word/document.xml#body[{body_index}]",
                )
            )
            continue
        package_path, _ = relationship
        if package_path not in package.namelist():
            continue
        data = package.read(package_path)
        content_hash = sha256(data).hexdigest()
        content_type = content_types.get(package_path) or None
        is_package = descriptor["type"] == "ole" and descriptor.get("prog_id") == "Package"
        inline_component = descriptor.get("inline_math_component")
        if descriptor["type"] == "image" and inline_component:
            kind = AssetKind.IMAGE
        elif descriptor["type"] == "image":
            kind = AssetKind.FORMULA_IMAGE if formula_candidate else AssetKind.IMAGE
        elif is_package:
            kind = AssetKind.ATTACHMENT
        else:
            kind = AssetKind.OLE_OBJECT

        key = (rel_id, kind)
        asset = asset_keys.get(key)
        if asset is None:
            filename = PurePosixPath(package_path).name
            asset = EmbeddedAsset(
                asset_id=stable_id(document_id, "asset", rel_id, kind.value),
                kind=kind,
                package_path=package_path,
                content_type=content_type,
                filename=filename,
                relationship_id=rel_id,
                data=data,
                metadata={
                    key: value
                    for key, value in descriptor.items()
                    if key not in {"relationship_id", "type"}
                },
            )
            asset_keys[key] = asset
            new_assets.append(asset)
            if kind is AssetKind.FORMULA_IMAGE:
                review = formula_reviews.get(source_hash, content_hash) if formula_reviews else None
                if review:
                    asset.metadata["review_status"] = "reviewed_visual"
                    asset.metadata["review_kind"] = review.review_kind
                    if review.latex:
                        asset.metadata["reviewed_latex"] = review.latex
                    asset.metadata["reviewer"] = review.reviewer
                    report.formula_reviewed_count += 1
                asset.metadata["ocr_status"] = "not_run"
                if formula_ocr is not None:
                    try:
                        candidate = formula_ocr.recognize(data, filename)
                        if candidate:
                            asset.metadata["ocr_candidate_latex"] = candidate
                            asset.metadata["ocr_status"] = "unverified"
                            report.formula_ocr_candidate_count += 1
                        else:
                            asset.metadata["ocr_status"] = "empty_result"
                    except Exception as exc:  # noqa: BLE001 - one failed OCR must not abort corpus ingest
                        asset.metadata["ocr_status"] = "failed"
                        report.issues.append(
                            IngestionIssue(
                                code="formula_ocr_failed",
                                severity=IssueSeverity.WARNING,
                                message=f"Local formula OCR failed: {type(exc).__name__}: {exc}",
                                locator=f"word/document.xml#body[{body_index}]",
                            )
                        )
                report.formula_image_count += 1
                if not review:
                    report.issues.append(
                        IngestionIssue(
                            code="formula_image_requires_transcription",
                            severity=IssueSeverity.WARNING,
                            message=(
                                "Formula is stored as an image. The image was preserved; a reviewed "
                                "transcription is required before its text is used for retrieval."
                            ),
                            locator=f"word/document.xml#body[{body_index}]",
                        )
                    )
            elif kind is AssetKind.IMAGE:
                report.image_count += 1
                if inline_component:
                    report.formula_inline_component_count += 1
            elif kind is AssetKind.ATTACHMENT:
                report.attachment_count += 1
                _extract_native_attachment(asset, document_id, new_assets, report)
            else:
                report.ole_object_count += 1

        if kind is AssetKind.FORMULA_IMAGE:
            block_kind = BlockKind.FORMULA
            text = f"[CÔNG THỨC DẠNG ẢNH: {asset.asset_id}]"
            if asset.metadata.get("reviewed_latex"):
                text += f"\n{asset.metadata['reviewed_latex']}"
        elif kind is AssetKind.IMAGE:
            block_kind = BlockKind.IMAGE
            text = (
                f"[THÀNH PHẦN CÔNG THỨC DẠNG ẢNH: {inline_component}]"
                if inline_component
                else f"[HÌNH ẢNH: {asset.asset_id}]"
            )
        else:
            block_kind = BlockKind.ATTACHMENT
            text = f"[TỆP ĐÍNH KÈM: {asset.safe_filename}]"
        blocks.append(
            DocumentBlock(
                block_id=stable_id(
                    document_id, "media", str(body_index), str(offset), asset.asset_id
                ),
                kind=block_kind,
                order=start_order + len(blocks) + 1,
                text=text,
                locator=f"word/document.xml#body[{body_index}]/media[{offset}]",
                asset_ids=[asset.asset_id],
                metadata={
                    "relationship_id": rel_id,
                    **(
                        {
                            "source_type": "image",
                            "review_status": (
                                "reviewed_visual"
                                if asset.metadata.get("review_status") == "reviewed_visual"
                                else "unverified"
                            ),
                            "review_kind": asset.metadata.get("review_kind"),
                            "ocr_status": asset.metadata.get("ocr_status", "not_run"),
                            "ocr_candidate_latex": asset.metadata.get("ocr_candidate_latex"),
                            "reviewed_latex": asset.metadata.get("reviewed_latex"),
                            "reviewer": asset.metadata.get("reviewer"),
                        }
                        if kind is AssetKind.FORMULA_IMAGE
                        else {}
                    ),
                },
            )
        )
    return blocks, new_assets


def _equation_image_component(element: etree._Element) -> str | None:
    """Read a one-character equation stored as a legacy Word picture field."""

    candidates = []
    if element.tag == _q("v", "shape"):
        candidates.append(element)
    candidates.extend(element.findall(".//v:shape", namespaces=NS))
    candidates.extend(element.xpath("ancestor::v:shape", namespaces=NS))
    for shape in candidates:
        equation_xml = shape.get("equationxml") or ""
        if not equation_xml:
            continue
        try:
            root = etree.fromstring(equation_xml.encode("utf-8"))
            values = [
                (item.text or "").strip()
                for item in root.iter()
                if etree.QName(item).namespace == MATH_NS
                and etree.QName(item).localname == "t"
                and (item.text or "").strip()
            ]
        except etree.XMLSyntaxError:
            values = re.findall(r"<m:t[^>]*>([^<]+)</m:t>", equation_xml)
        value = "".join(values).strip()
        if value in INLINE_MATH_OPERATORS:
            return value
    return None


def _extract_native_attachment(
    ole_asset: EmbeddedAsset,
    document_id: str,
    new_assets: list[EmbeddedAsset],
    report: ExtractionReport,
) -> None:
    try:
        import olefile
    except ImportError:
        report.issues.append(
            IngestionIssue(
                code="olefile_dependency_missing",
                severity=IssueSeverity.WARNING,
                message="OLE package was preserved but its native payload was not unpacked.",
            )
        )
        return
    try:
        ole = olefile.OleFileIO(BytesIO(ole_asset.data))
        stream_name = next(
            (parts for parts in ole.listdir() if parts and parts[-1] == "\x01Ole10Native"), None
        )
        if stream_name is None:
            return
        native = ole.openstream(stream_name).read()
        filename, payload = _parse_ole10native(native)
        if not payload:
            return
        suffix = PurePosixPath(filename).suffix.casefold()
        content_type = {
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".pdf": "application/pdf",
        }.get(suffix, "application/octet-stream")
        child = EmbeddedAsset(
            asset_id=stable_id(document_id, "attachment", ole_asset.asset_id, filename),
            kind=AssetKind.ATTACHMENT,
            package_path=f"{ole_asset.package_path}#Ole10Native",
            content_type=content_type,
            filename=filename,
            relationship_id=ole_asset.relationship_id,
            data=payload,
            parent_asset_id=ole_asset.asset_id,
        )
        new_assets.append(child)
        report.issues.append(
            IngestionIssue(
                code="embedded_attachment_extracted",
                severity=IssueSeverity.INFO,
                message=f"Extracted embedded attachment {filename}; recursive ingest is pending.",
            )
        )
    except (OSError, ValueError, struct.error) as exc:
        report.issues.append(
            IngestionIssue(
                code="embedded_attachment_unpack_failed",
                severity=IssueSeverity.WARNING,
                message=f"OLE package was preserved but could not be unpacked: {exc}",
            )
        )


def _parse_ole10native(data: bytes) -> tuple[str, bytes]:
    def read_c_string(position: int) -> tuple[str, int]:
        end = data.find(b"\x00", position)
        if end < 0:
            raise ValueError("unterminated Ole10Native string")
        raw = data[position:end]
        return raw.decode("cp1252", errors="replace"), end + 1

    # Some producers include a two-byte flags field after the total size; try both layouts.
    for position in (6, 4):
        try:
            filename, position = read_c_string(position)
            _, position = read_c_string(position)
            position += 8
            _, position = read_c_string(position)
            payload_size = struct.unpack_from("<I", data, position)[0]
            position += 4
            payload = data[position : position + payload_size]
            if filename and payload_size and len(payload) == payload_size:
                return PurePosixPath(filename.replace("\\", "/")).name, payload
        except (ValueError, struct.error):
            continue
    raise ValueError("unsupported Ole10Native layout")


def _cell_paragraph_content(paragraph: etree._Element) -> list[TableCellContent]:
    """Read text/media in document order, retaining every image occurrence.

    Only the preferred branch of mc:AlternateContent is emitted, so Choice and
    Fallback do not show the same picture twice in a table cell.
    """
    parts: list[TableCellContent] = []

    def append_text(value: str) -> None:
        if not value:
            return
        if parts and parts[-1].kind == "text":
            parts[-1].text += value
        else:
            parts.append(TableCellContent(kind="text", text=value))

    def visit(node: etree._Element, *, alternate: bool = False) -> None:
        if node.tag == _q("m", "oMath"):
            if not alternate:
                append_text(inline_math_component(node) or math_marker(node))
            return
        if node.tag == _q("mc", "AlternateContent"):
            choices = [child for child in node if child.tag == _q("mc", "Choice")]
            fallback = next(
                (child for child in node if child.tag == _q("mc", "Fallback")), None
            )
            primary = choices[0] if choices else fallback
            if primary is None:
                return
            start = len(parts)
            visit(primary, alternate=alternate)
            primary_ids = {
                (part.relationship_id, part.media_type)
                for part in parts[start:]
                if part.relationship_id
            }
            for other in node:
                if other is primary:
                    continue
                before_alternative = len(parts)
                visit(other, alternate=True)
                parts[before_alternative:] = [
                    part
                    for part in parts[before_alternative:]
                    if (part.relationship_id, part.media_type) not in primary_ids
                ]
            return
        if node.tag in {_q("w", "pPr"), _q("w", "rPr")}:
            return
        if node.tag == _q("w", "t"):
            if not alternate:
                append_text(node.text or "")
            return
        if node.tag == _q("w", "tab"):
            if not alternate:
                append_text("\t")
            return
        if node.tag in {_q("w", "br"), _q("w", "cr")}:
            if not alternate:
                append_text("\n")
            return
        if node.tag == _q("w", "footnoteReference"):
            if not alternate:
                note_id = node.get(_q("w", "id"), "")
                if note_id:
                    append_text(f"[^{note_id}]")
            return
        if node.tag in {_q("a", "blip"), _q("v", "imagedata"), _q("o", "OLEObject")}:
            rel_key = _q("r", "embed") if node.tag == _q("a", "blip") else _q("r", "id")
            rel_id = node.get(rel_key)
            if rel_id:
                is_ole = node.tag == _q("o", "OLEObject")
                kind = "attachment" if is_ole else "image"
                parts.append(
                    TableCellContent(
                        kind=f"alternate_{kind}" if alternate else kind,
                        relationship_id=rel_id,
                        media_type="ole" if is_ole else "image",
                    )
                )
            return
        for child in node:
            visit(child, alternate=alternate)

    visit(paragraph)
    return parts


def _link_table_media(table: TableData, media_blocks: list[DocumentBlock]) -> None:
    """Bind cell occurrences to extracted assets without losing media evidence blocks."""
    by_relationship: dict[tuple[str, str], DocumentBlock] = {}
    for block in media_blocks:
        rel_id = block.metadata.get("relationship_id")
        if rel_id and block.asset_ids:
            media_type = "ole" if block.kind is BlockKind.ATTACHMENT else "image"
            by_relationship[(str(rel_id), media_type)] = block

    def visit(current: TableData) -> None:
        for cell in current.cells:
            for part in cell.content:
                if part.kind not in {
                    "image", "attachment", "alternate_image", "alternate_attachment"
                }:
                    continue
                block = by_relationship.get((part.relationship_id or "", part.media_type or ""))
                if block is None:
                    continue
                part.asset_id = block.asset_ids[0]
                if block.kind is BlockKind.FORMULA:
                    if part.kind == "image":
                        part.kind = "formula_image"
                    part.reviewed_latex = block.metadata.get("reviewed_latex")
                    part.ocr_candidate_latex = block.metadata.get("ocr_candidate_latex")
                    part.ocr_status = block.metadata.get("ocr_status")
                cell.asset_ids.append(part.asset_id)
                block.metadata["rendered_in_table"] = True
            for nested in cell.nested_tables:
                visit(nested)

    visit(table)


def _table_data(table_element: etree._Element, report: ExtractionReport) -> TableData:
    rows = table_element.findall("w:tr", namespaces=NS)
    cells: list[TableCell] = []
    active_vertical: dict[int, TableCell] = {}
    max_columns = 0
    has_merged = False
    table_footnotes: list[str] = []

    for row_index, row in enumerate(rows):
        column = 0
        continued_columns: set[int] = set()
        for tc in row.findall("w:tc", namespaces=NS):
            grid_span_element = tc.find("w:tcPr/w:gridSpan", namespaces=NS)
            column_span = (
                int(grid_span_element.get(_q("w", "val"), "1"))
                if grid_span_element is not None
                else 1
            )
            vertical_element = tc.find("w:tcPr/w:vMerge", namespaces=NS)
            vertical_value = (
                vertical_element.get(_q("w", "val"), "continue")
                if vertical_element is not None
                else None
            )
            paragraph_parts: list[str] = []
            cell_spans: list[InlineSpan] = []
            nested_tables: list[TableData] = []
            content: list[TableCellContent] = []
            for child in tc:
                if child.tag == _q("w", "p"):
                    paragraph_text, spans, footnote_ids = _paragraph_content(child)
                    if paragraph_text:
                        paragraph_parts.append(paragraph_text)
                    cell_spans.extend(spans)
                    table_footnotes.extend(footnote_ids)
                    report.paragraph_count += 1
                    report.footnote_reference_count += len(footnote_ids)
                    report.superscript_span_count += sum(span.superscript for span in spans)
                    report.subscript_span_count += sum(span.subscript for span in spans)
                    paragraph_content = _cell_paragraph_content(child)
                    if paragraph_content:
                        if content:
                            content.append(TableCellContent(kind="break"))
                        content.extend(paragraph_content)
                elif child.tag == _q("w", "tbl"):
                    report.table_count += 1
                    nested = _table_data(child, report)
                    if content:
                        content.append(TableCellContent(kind="break"))
                    content.append(
                        TableCellContent(
                            kind="nested_table", nested_table_index=len(nested_tables)
                        )
                    )
                    nested_tables.append(nested)
                    paragraph_parts.append(nested.as_text())
                    table_footnotes.extend(nested.footnote_ids)
            text = "\n".join(paragraph_parts).strip()

            if vertical_value == "continue" and column in active_vertical:
                origin = active_vertical[column]
                origin.row_span += 1
                new_text = bool(text and text not in origin.text)
                if new_text:
                    origin.text = "\n".join(value for value in (origin.text, text) if value)
                    origin.spans.extend(cell_spans)
                has_media = any(
                    part.kind in {"image", "attachment", "alternate_image", "alternate_attachment"}
                    for part in content
                )
                if new_text or has_media or nested_tables:
                    if origin.content:
                        origin.content.append(TableCellContent(kind="break"))
                    offset = len(origin.nested_tables)
                    for part in content:
                        if not new_text and part.kind in {"text", "break"}:
                            continue
                        if part.kind == "nested_table" and part.nested_table_index is not None:
                            part.nested_table_index += offset
                        origin.content.append(part)
                    origin.nested_tables.extend(nested_tables)
                continued_columns.update(range(column, column + column_span))
                has_merged = True
                report.merged_cell_count += 1
            else:
                cell = TableCell(
                    row=row_index,
                    column=column,
                    row_span=1,
                    column_span=column_span,
                    text=text,
                    spans=cell_spans,
                    nested_tables=nested_tables,
                    content=content,
                )
                cells.append(cell)
                if vertical_value == "restart":
                    for occupied in range(column, column + column_span):
                        active_vertical[occupied] = cell
                if column_span > 1 or vertical_value == "restart":
                    has_merged = True
                    report.merged_cell_count += 1
            column += column_span
        for active_column in tuple(active_vertical):
            if (
                active_column not in continued_columns
                and active_vertical[active_column].row < row_index
            ):
                del active_vertical[active_column]
        max_columns = max(max_columns, column)

    # Keep ordered tokens only where needed. Plain text cells already have the
    # original text/spans; avoiding duplicate tokens keeps JSONL sizes stable.
    for cell in cells:
        if not any(
            part.kind in {"image", "attachment", "alternate_image", "alternate_attachment", "nested_table"}
            for part in cell.content
        ):
            cell.content.clear()

    return TableData(
        rows=len(rows),
        columns=max_columns,
        cells=cells,
        has_merged_cells=has_merged,
        footnote_ids=list(dict.fromkeys(table_footnotes)),
    )
