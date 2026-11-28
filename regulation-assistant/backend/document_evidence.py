"""Bounded original-page inspection for tables, figures, formulae and page breaks."""
import base64
import hashlib
import re

import pymupdf as fitz

from .analysis import UNRECOGNIZED_GLYPH, compact


def planned_pages(sources, limit=8):
    groups = {"old": [], "new": []}
    for source in sorted(sources.values(), key=lambda row: row.get("recheck_priority", 0), reverse=True):
        side = source.get("side")
        if side not in groups:
            continue
        for page in range(source["page"], source.get("end_page", source["page"]) + 1):
            key = (source["document"], page)
            if key not in groups[side]:
                groups[side].append(key)
    pages = []
    for index in range(max(map(len, groups.values()), default=0)):
        for side in ("old", "new"):
            if index < len(groups[side]) and len(pages) < limit:
                document, page = groups[side][index]
                pages.append((document, page, side))
    return pages, sum(map(len, groups.values())) > len(pages)


def inspect_pages(sources, documents, paths, limit=8):
    plan, truncated = planned_pages(sources, limit)
    documents = {row["id"]: row for row in documents}
    pages, added, warnings = [], {}, []
    if truncated:
        warnings.append(f"关联内容超过本次 {limit} 页原页核对预算；未覆盖页仍需另行核对")
    for document_id, number, side in plan:
        if document_id not in paths or document_id not in documents:
            warnings.append(f"关联 PDF 原件无法读取：{document_id} 第 {number} 页")
            continue
        with fitz.open(paths[document_id]) as pdf:
            if not 1 <= number <= len(pdf):
                warnings.append(f"关联页码超出 PDF 范围：第 {number} 页")
                continue
            page = pdf[number - 1]
            text = page.get_text(sort=True)
            flags, tables = [], []
            if len(compact(text)) < 80:
                flags.append("low_text")
            if UNRECOGNIZED_GLYPH.search(text):
                flags.append("formula_glyph")
            if any(block["type"] == 1 and fitz.Rect(block["bbox"]).get_area() > page.rect.get_area() * .035
                   for block in page.get_text("dict")["blocks"]):
                flags.append("figure")
            if re.search(r"公式|OLC|\b(?:sin|cos)\b|∫|Σ|∑|√|[₀₁₂₃₄₅₆₇₈₉]", text):
                flags.append("formula")
            table_candidate = bool(re.search(r"表\s*(?:[A-Z]\s*\.?\s*)?\d|\bTable\s+\d", text, re.I))
            try:
                complex_vectors = table_candidate and len(page.get_drawings()) > 2500
                if complex_vectors:
                    flags.append("table_extraction_complex")
                for table in page.find_tables().tables if table_candidate and not complex_vectors else []:
                    cells = [[str(cell or "").replace("\n", " ") for cell in row] for row in table.extract()]
                    if cells:
                        tables.append({"bbox": list(table.bbox), "rows": cells})
            except (ValueError, RuntimeError):
                flags.append("table_extraction_failed")
            if tables:
                flags.append("table")
            elif table_candidate:
                flags.append("table_layout_unresolved")
            source_id = f"page-{document_id}-{number}"
            table_text = "\n\n".join("\n".join(" | ".join(row) for row in table["rows"]) for table in tables)
            # Native text and tables remain distinct from visual transcription.
            if compact(text) or table_text:
                added[source_id] = {"id": source_id, "document": document_id,
                    "filename": documents[document_id]["name"], "number": f"原页 {number}",
                    "page": number, "end_page": number, "side": side, "context": True,
                    "method": "native_page", "text": text + ("\n\n原页表格（按行列）：\n" + table_text if table_text else "")}
            pages.append({"document": document_id, "page": number, "side": side,
                "source_id": source_id, "flags": flags, "tables": tables,
                "priority": max((source.get("recheck_priority", 0) for source in sources.values()
                    if source["document"] == document_id and source["page"] <= number <= source.get("end_page", source["page"])), default=0),
                "text_digest": hashlib.sha256(text.encode()).hexdigest()})
    return {"pages": pages, "sources": added, "warnings": warnings}


def page_image(path, number):
    with fitz.open(path) as pdf:
        if not 1 <= number <= len(pdf):
            raise ValueError("原页页码超出范围")
        pixmap = pdf[number - 1].get_pixmap(matrix=fitz.Matrix(1.6, 1.6), alpha=False)
        return "data:image/jpeg;base64," + base64.b64encode(pixmap.tobytes("jpeg", jpg_quality=85)).decode()
