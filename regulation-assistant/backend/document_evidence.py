"""Bounded original-page inspection for tables, figures, formulae and page breaks."""
import base64
import hashlib
import re
from io import BytesIO
from PIL import Image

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
            if re.search(r"公式|OLC|\b(?:sin|cos)\b|∫|Σ|∑|√[ \t]*[\dA-Za-z(]|[₀₁₂₃₄₅₆₇₈₉]", text):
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


def apply_scope_regions(inspection, roots_by_document, sources, paths):
    """Crop shared-page visual evidence at real chapter boundaries."""
    for info in inspection['pages']:
        roots = roots_by_document.get(info['document'], [])
        if not roots:
            continue
        with fitz.open(paths[info['document']]) as pdf:
            page = pdf[info['page'] - 1]
            active = any(source['document'] == info['document'] and source['page'] < info['page'] <= source.get('end_page', source['page'])
                and any(source['number'] == root or source['number'].startswith(root + '.') for root in roots)
                for source in sources.values())
            start, clips = 36.0 if active else None, []
            lines = sorted(((''.join(span['text'] for span in line['spans']), line['bbox'])
                for block in page.get_text('dict')['blocks'] for line in block.get('lines', [])), key=lambda row: row[1][1])
            for text, bbox in lines:
                match = re.match(r'^\s*((?:[A-Z]\s*\.\s*)?\d+(?:\s*\.\s*\d+)*)(?:\s+|$|(?=[\u3400-\u9fff]))', text)
                if not match:
                    continue
                number = re.sub(r'\s+', '', match[1])
                inside = any(number == root or number.startswith(root + '.') for root in roots)
                boundary = inside or any(number.startswith(root.rsplit('.', 1)[0] + '.') if '.' in root else bool(re.match(r'^[1-9]$', number)) for root in roots)
                if not boundary:
                    continue
                if inside and not active:
                    start, active = max(0, bbox[1] - 4), True
                elif active and not inside:
                    if bbox[1] > start:
                        clips.append([36, start, page.rect.width - 36, bbox[1] - 2])
                    active, start = False, None
            if active:
                clips.append([36, start, page.rect.width - 36, page.rect.height - 36])
            info['clips'] = clips
            if not clips:
                info['flags'] = []
                continue
            native = inspection['sources'].get(info['source_id'])
            if native:
                native['text'] = '\n'.join(page.get_text(clip=fitz.Rect(clip), sort=True) for clip in clips)
                native['scope_clips'] = clips
    return inspection


def match_embedded_figures(inspection, paths):
    """Exact decoded pixel equality is evidence of the image, not of all prose."""
    records = []
    for info in inspection['pages']:
        if 'figure' not in info['flags']:
            continue
        with fitz.open(paths[info['document']]) as pdf:
            page = pdf[info['page'] - 1]
            for block in page.get_text('dict')['blocks']:
                if block['type'] != 1 or fitz.Rect(block['bbox']).get_area() <= page.rect.get_area() * .035:
                    continue
                if info.get('clips') and not any(fitz.Rect(clip).intersects(fitz.Rect(block['bbox'])) for clip in info['clips']):
                    continue
                with Image.open(BytesIO(block['image'])) as bitmap:
                    pixels = bitmap.convert('RGB')
                    digest = hashlib.sha256(str(pixels.size).encode() + pixels.tobytes()).hexdigest()
                records.append({'document': info['document'], 'page': info['page'], 'side': info['side'],
                    'bbox': list(block['bbox']), 'pixel_sha256': digest})
    for info in inspection['pages']:
        own = [row for row in records if row['document'] == info['document'] and row['page'] == info['page']]
        matched = []
        for row in own:
            counterpart = next((other for other in records if other['side'] != row['side'] and other['pixel_sha256'] == row['pixel_sha256']), None)
            if counterpart:
                matched.append({**row, 'counterpart_document': counterpart['document'], 'counterpart_page': counterpart['page']})
        if own and len(matched) == len(own):
            info['identical_figures'] = matched
            info['flags'] = [flag for flag in info['flags'] if flag != 'figure']
    return records


def page_image(path, number, clips=None):
    with fitz.open(path) as pdf:
        if not 1 <= number <= len(pdf):
            raise ValueError("原页页码超出范围")
        page = pdf[number - 1]
        if not clips:
            pixmap = page.get_pixmap(matrix=fitz.Matrix(1.6, 1.6), alpha=False)
            data = pixmap.tobytes('jpeg', jpg_quality=85)
        else:
            pieces = [Image.open(BytesIO(page.get_pixmap(matrix=fitz.Matrix(1.6, 1.6), alpha=False, clip=fitz.Rect(clip)).tobytes('png'))).convert('RGB') for clip in clips]
            image = Image.new('RGB', (max(piece.width for piece in pieces), sum(piece.height for piece in pieces)), 'white')
            top = 0
            for piece in pieces:
                image.paste(piece, (0, top)); top += piece.height
            stream = BytesIO(); image.save(stream, format='JPEG', quality=85); data = stream.getvalue()
        return "data:image/jpeg;base64," + base64.b64encode(data).decode()
