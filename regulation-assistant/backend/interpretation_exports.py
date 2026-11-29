"""Fill the reusable native slide template from a frozen, effective review snapshot.

This application runtime uses its existing python-pptx dependency; template
authoring is kept separately in tools/build-review-template.mjs.
"""
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from typing import Literal
from uuid import uuid4

import pymupdf as fitz
from fastapi import HTTPException
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Pt
from pydantic import BaseModel, ConfigDict, Field
from PIL import Image, ImageFont

from .analysis import compact
from .effective import effective_conclusion, effective_findings
from .interpretation import TOPICS

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "assets/templates/regulation-review-v2.pptx"
TEMPLATE_INFO = ROOT / "assets/templates/regulation-review-v2.json"
STATUS = {"approved": "工程师已确认", "pending": "待工程师审核", "needs_edit": "有未处理疑问"}
CLASSIFICATION = {"substantive": "技术变化", "uncertain": "待核对", "editorial": "表达调整"}
FONT = "Microsoft YaHei"


class PresentationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    scope: Literal["draft", "confirmed"] = "confirmed"
    conclusion_ids: list[str] | None = Field(default=None, max_length=500)
    revisions: dict[str, int]
    include_evidence: bool = True
    include_editorial: bool = False
    title: str | None = Field(default=None, min_length=1, max_length=140)


@lru_cache(maxsize=64)
def measure_font(points, bold=False):
    windows = Path("C:/Windows/Fonts")
    font = windows / ("msyhbd.ttc" if bold else "msyh.ttc")
    if font.is_file():
        return ImageFont.truetype(str(font), round(points * 4 / 3))
    return None


def wrapped_lines(text, width, points, bold=False):
    """Conservative CJK/Latin line measure in the template's pixel geometry."""
    capacity = width * .96
    font = measure_font(points, bold)
    def measure(value):
        if font:
            return font.getlength(value)
        return sum(1 if unicodedata.east_asian_width(char) in "WF" else .57 for char in value) * points * 4 / 3
    lines = []
    for paragraph in str(text or "").split("\n"):
        current, used = "", 0.0
        tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9_./%±+\-]*|.", paragraph)
        for token in tokens:
            weight = measure(token)
            if current and used + weight > capacity and token not in "，。；：、）】》！？":
                lines.append(current)
                current, used = "", 0
            current += token
            used += weight
        lines.append(current)
    return lines


def text_pages(text, width=1472, points=16, lines=10):
    rows = wrapped_lines(text, width, points)
    return ["\n".join(rows[start:start + lines]) for start in range(0, len(rows), lines)] or [""]


def make_snapshot(task, request):
    result = task.get("interpretation", {})
    if result.get("status") != "ready" or result.get("run_id") != request.run_id:
        raise HTTPException(409, "解读版本已改变，请重新打开导出面板")
    indexed = {row["id"]: row for row in result["conclusions"]}
    if request.conclusion_ids is not None and (not request.conclusion_ids or len(request.conclusion_ids) != len(set(request.conclusion_ids))):
        raise HTTPException(422, "请选择至少一项解读，且不要重复选择")
    ids = request.conclusion_ids if request.conclusion_ids is not None else list(indexed)
    if set(ids) - set(indexed):
        raise HTTPException(409, "导出事项已变化，请重新选择")
    rows = []
    for key in ids:
        raw = indexed[key]
        item = effective_conclusion(raw)
        if request.scope == "confirmed" and item["status"] != "approved":
            continue
        if not request.include_editorial and item["classification"] == "editorial":
            continue
        if request.revisions.get(key) != item["revision"]:
            raise HTTPException(409, "审核内容已改变，请重新打开导出面板，避免导出过时结论")
        item["findings"] = effective_findings(result, raw)
        item["source_unit_ids"] = [unit for finding in result.get("findings", [])
            if finding["id"] in raw.get("member_ids", []) for unit in finding.get("unit_ids", [])]
        rows.append(item)
    if not rows:
        raise HTTPException(422, "当前选择中没有可导出事项；请先确认解读，或选择送审草稿")
    selected = {row["id"] for row in rows}
    snapshot = {"task_id": task["id"], "title": request.title or task["title"],
        "old_version": task.get("old_version", ""), "new_version": task.get("new_version", ""),
        "condition": task.get("condition", task.get("scope", "")), "run_id": result["run_id"],
        "scope": request.scope, "conclusions": rows, "sources": deepcopy(result.get("sources", {})),
        "questions": [deepcopy(q) for q in result.get("questions", []) if q["conclusion_id"] in selected and q["status"] == "open"],
        "documents": [{k: row.get(k) for k in ("id", "name", "sha256", "role")} for row in task.get("documents", [])],
        "include_evidence": request.include_evidence, "template_version": 2}
    snapshot["digest"] = hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    snapshot["created_at"] = datetime.now(timezone.utc).isoformat()
    return snapshot


def set_text(shape, value):
    frame = shape.text_frame
    original = frame.paragraphs[0]
    run_properties = deepcopy(original.runs[0]._r.rPr) if original.runs and original.runs[0]._r.rPr is not None else None
    paragraph_properties = deepcopy(original._p.pPr) if original._p.pPr is not None else None
    frame.clear()
    for index, line in enumerate(str(value or "").split("\n")):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        if paragraph_properties is not None:
            if paragraph._p.pPr is not None:
                paragraph._p.remove(paragraph._p.pPr)
            paragraph._p.insert(0, deepcopy(paragraph_properties))
        paragraph.line_spacing = 1.12
        paragraph.space_after = Pt(0)
        run = paragraph.add_run()
        run.text = line
        if run_properties is not None:
            run._r.insert(0, deepcopy(run_properties))
        run.font.name = FONT


class TemplateDeck:
    def __init__(self, snapshot):
        self.presentation = Presentation(TEMPLATE)
        self.base_notes = json.dumps({key: snapshot[key] for key in ("task_id", "run_id", "created_at", "scope")}, ensure_ascii=False)
        self.base_notes += "\n" + json.dumps({"snapshot_digest": snapshot["digest"]})
        info = json.loads(TEMPLATE_INFO.read_text(encoding="utf-8"))
        self.bank = {row["key"]: self.presentation.slides[row["slide"]] for row in info["layouts"]}
        for entry in list(self.presentation.slides._sldIdLst):
            self.presentation.part.drop_rel(entry.rId)
            self.presentation.slides._sldIdLst.remove(entry)
        self.manifest = []

    def add(self, key, values, notes="", image=None, rows=None, conclusion_id=None):
        source = self.bank[key]
        slide = self.presentation.slides.add_slide(source.slide_layout)
        background = source._element.cSld.find("{http://schemas.openxmlformats.org/presentationml/2006/main}bg")
        if background is not None:
            slide._element.cSld.insert(0, deepcopy(background))
        # The reusable asset has native text/tables and no external relationships.
        for shape in source.shapes:
            slide.shapes._spTree.insert_element_before(deepcopy(shape.element), "p:extLst")
        for shape in list(slide.shapes):
            if shape.has_text_frame and shape.name.startswith("ra:"):
                field = shape.name[3:]
                value = values.get(field)
                if field == "page": value = f"{len(self.presentation.slides):02d}"
                if field == "conclusion" and value is None:
                    value = values.get('title', '')
                    if len(value) > 60:
                        value = '本页为送审依据，技术判断及适用边界见正文'
                if field == 'impact' and value:
                    lines = wrapped_lines(value, shape.width / 9525, 16)
                    capacity = max(1, int(shape.height / 9525 / (16 * 4 / 3 * 1.12)))
                    if len(lines) > capacity:
                        clause = re.split(r'(?<=[；。！？])', value, maxsplit=1)[0]
                        lines = wrapped_lines(clause, shape.width / 9525, 16)
                        if len(lines) > capacity:
                            lines = ['完整工程关注见附录和本页备注']
                    value = '\n'.join(lines)

                if value is not None:
                    set_text(shape, value)
                elif "【" in shape.text:
                    set_text(shape, "")
                if field == "title":
                    for size in (32, 30, 28, 26, 24):
                        lines = wrapped_lines(shape.text, shape.width / 9525, size, bold=True)
                        if len(lines) > 1 and len(lines[-1].strip()) < 4 and size > 18:
                            continue
                        if len(lines) * size * 4 / 3 * 1.12 <= shape.height / 9525:
                            for paragraph in shape.text_frame.paragraphs:
                                for run in paragraph.runs: run.font.size = Pt(size)
                            break
                if field == "image":
                    if image:
                        stream = BytesIO(image)
                        with fitz.open(stream=image, filetype="png") as bitmap:
                            size = bitmap[0].rect
                        ratio = min(shape.width / size.width, shape.height / size.height)
                        width, height = int(size.width * ratio), int(size.height * ratio)
                        slide.shapes.add_picture(stream, shape.left + (shape.width - width) // 2,
                                                 shape.top + (shape.height - height) // 2, width, height)
                    shape.element.getparent().remove(shape.element)
            if shape.has_table:
                if rows:
                    while len(shape.table.rows) > len(rows):
                        shape.table._tbl.remove(shape.table.rows[len(shape.table.rows) - 1]._tr)
                    shape.height = len(rows) * 102 * 9525
                    for row in shape.table.rows:
                        row.height = 102 * 9525
                for ri, row in enumerate(shape.table.rows):
                    for ci, cell in enumerate(row.cells):
                        value = (rows[ri][ci] if rows and ri < len(rows) else "")
                        # Table headers remain native; new values inherit the template cell style.
                        set_text(cell, value)
                impact = next((item for item in slide.shapes if item.name == "ra:impact"), None)
                if impact is not None:
                    impact.top = shape.top + shape.height + 24 * 9525
        slide.notes_slide.notes_text_frame.text = notes or self.base_notes
        self.manifest.append({"slide": len(self.presentation.slides), "layout": key, "conclusion_id": conclusion_id})
        return slide


def evidence_caption(item, sources):
    refs = []
    for piece in item.get("evidence", []):
        source = sources.get(piece["source_id"])
        if not source: continue
        text = f"{'旧' if source['side'] == 'old' else '新'}：{source['filename']} {source['number']} · PDF第{source['page']}页"
        if text not in refs: refs.append(text)
    return "\n".join(refs)


def slide_notes(item, snapshot):
    return json.dumps({"task_id": snapshot["task_id"], "run_id": snapshot["run_id"],
        "snapshot_digest": snapshot["digest"], "conclusion_id": item["id"], "revision": item["revision"],
        "review_status": item["status"], "reviewed_at": item.get("reviewed_at"),
        "effective_summary": item["summary"], "engineering_impact": item.get("engineering_impact", ""),
        "unresolved": item.get("unresolved", []), "review_note": item.get("review_note", ""),
        "findings": item["findings"], "sources": evidence_caption(item, snapshot["sources"]),
        "evidence": item.get("evidence", [])}, ensure_ascii=False, indent=2)


def footer(item, snapshot):
    refs = evidence_caption(item, snapshot["sources"]).splitlines()
    return '\n'.join(next((ref for ref in refs if ref.startswith(side)), '') for side in ('旧：', '新：')).strip()


def source_image(source, path, quote=""):
    with fitz.open(path) as pdf:
        segments = source.get('table', {}).get('segments', [])
        if source.get('method') == 'logical_table' and segments:
            pieces, regions = [], []
            for segment in segments:
                page = pdf[segment['page'] - 1]
                clip = (fitz.Rect(segment['bbox']) + (-6, -6, 6, 6)) & page.rect
                # A native finder may include preceding prose as a spurious
                # first row. Crop from the first retained real table row.
                wanted = [compact(cell) for cell in segment['rows'][0]]
                for detected in page.find_tables().tables:
                    if max(abs(a - b) for a, b in zip(detected.bbox, segment['bbox'])) > 1:
                        continue
                    for index, row in enumerate(detected.extract()):
                        if [compact(cell or '') for cell in row] == wanted:
                            clip.y0 = max(clip.y0, detected.rows[index].bbox[1] - 6)
                            break
                regions.append({**segment, 'bbox': list(clip)})
                raw = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False, clip=clip).tobytes('png')
                pieces.append(Image.open(BytesIO(raw)).convert('RGB'))
            image = Image.new('RGB', (max(piece.width for piece in pieces), sum(piece.height for piece in pieces) + 16 * (len(pieces) - 1)), 'white')
            top = 0
            for piece in pieces:
                image.paste(piece, (0, top))
                top += piece.height + 16
            stream = BytesIO(); image.save(stream, format='PNG')
            return stream.getvalue(), {'document': source['document'], 'page': segments[0]['page'],
                'pages': [segment['page'] for segment in segments], 'segments': regions,
                'kind': '跨页表格归并局部' if len(segments) > 1 else '原页表格局部'}
        candidates = []
        table_quote = "表" in quote or len(set(re.findall(r"\d+(?:\.\d+)?", quote))) >= 5
        figure_quote = bool(re.search(r"图\s*(?:[A-Z]\s*\.?\s*)?\d|\bFigure\s+\d", quote, re.I))
        tokens = set(re.findall(r"[A-Za-z0-9]+|[\u3400-\u9fff]{2,6}", quote))
        numbers = range(source["page"], min(source.get("end_page", source["page"]), source["page"] + 3) + 1)
        for number in numbers:
            page = pdf[number - 1]
            lines = [("".join(span["text"] for span in line["spans"]), fitz.Rect(line["bbox"]))
                     for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])]
            lines.sort(key=lambda line: line[1].y0)
            labels = re.findall(r"表\s*(?:[A-Z]\s*\.?\s*)?\d+(?:[.\-－]\d+)*", quote)
            for label in labels:
                caption = next((rect for text, rect in lines
                    if re.match(re.escape(compact(label)) + r"(?![\d.\-－])", compact(text))), None)
                if caption is None: continue
                following = [rect.y0 for text, rect in lines if rect.y0 > caption.y1 + 6
                    and re.match(r"\s*(?:(?:[A-Z]\.)?\d+(?:\.\d+)+(?:\s|$)|表\s*(?:[A-Z]\.?)?\d)", text)]
                bottom = min(following, default=page.rect.y1 - 42)
                clip = fitz.Rect(36, caption.y0 - 6, page.rect.x1 - 36, bottom - 5) & page.rect
                if clip.height > 30:
                    candidates.append((200, number, clip, "原页表格局部"))
            for block in page.get_text("dict")["blocks"]:
                if figure_quote and block["type"] == 1 and fitz.Rect(block["bbox"]).get_area() > page.rect.get_area() * .035:
                    rect = fitz.Rect(block["bbox"]) + (-8, -8, 8, 32)
                    candidates.append((40 if table_quote else 100, number, rect & page.rect, "原页图示局部"))
            page_text = page.get_text(sort=True)
            if re.search(r"表\s*(?:[A-Z]\s*\.?\s*)?\d|\bTable\s+\d", page_text, re.I) and len(page.get_drawings()) <= 2500:
                try:
                    for table in page.find_tables().tables:
                        content = compact(" ".join(str(cell or "") for row in table.extract() for cell in row))
                        overlap = sum(compact(token) in content for token in tokens)
                        if not table_quote or overlap < 2:
                            continue
                        score = (100 if table_quote else 10) + overlap * 3
                        candidates.append((score, number, (fitz.Rect(table.bbox) + (-8, -28, 8, 8)) & page.rect, "原页表格局部"))
                except (ValueError, RuntimeError):
                    pass
            # A graphic elsewhere on the same page is not evidence for this quote.
            # Prefer the actual cited text when no relevant table/figure is named.
            matches = []
            target = compact(quote)
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    value = compact("".join(span["text"] for span in line["spans"]))
                    if len(value) >= 8 and (value in target or target[:25] in value or value[:25] in target):
                        matches.append(fitz.Rect(line["bbox"]))
            if matches:
                clip = matches[0]
                for rect in matches[1:]: clip |= rect
                clip = fitz.Rect(max(0, page.rect.x0 + 36), clip.y0 - 4,
                                 min(page.rect.x1, page.rect.x1 - 36), clip.y1 + 4)
                candidates.append((70, number, clip & page.rect, "原页引文局部"))
        if candidates:
            _, number, clip, kind = max(candidates, key=lambda value: value[0])
        else:
            number, kind = source["page"], "完整原页"
            clip = pdf[number - 1].rect
        image = pdf[number - 1].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False, clip=clip).tobytes("png")
        return image, {"document": source["document"], "page": number, "kind": kind, "bbox": list(clip)}


def parameter_rows(item, changes):
    ids = {unit for finding in item["findings"] for unit in finding.get("unit_ids", [])}
    if item.get("reviewed_findings"):
        ids = set(item.get("source_unit_ids", []))
    effective_old = compact(" ".join(f.get("old_requirement", "") for f in item["findings"]))
    effective_new = compact(" ".join(f.get("new_requirement", "") for f in item["findings"]))
    rows = []
    for change in changes:
        if change["id"] not in ids: continue
        for field in change.get("fields", []):
            if not field.get("old") or not field.get("new"): continue
            if not compact(field["old"]) in compact((change.get("old") or {}).get("text", "")): continue
            if not compact(field["new"]) in compact((change.get("new") or {}).get("text", "")): continue
            if item.get("reviewed_findings") and (compact(field["old"]) not in effective_old or compact(field["new"]) not in effective_new): continue
            rows.append([field["name"],
                f"{field['old']} {field.get('unit', '')}\n{field.get('old_tolerance', '')}",
                f"{field['new']} {field.get('unit', '')}\n{field.get('new_tolerance', '')}"])
    return rows


def slide_excerpt(text, fallback):
    # Use an existing complete sentence; never invent or truncate a technical claim.
    sentence = re.split(r'(?<=[。！？])|\n', text.strip(), maxsplit=1)[0]
    return sentence if len(sentence) <= 110 else fallback


def cited_sources(item, sources, side, paths):
    cited = {piece['source_id'] for piece in item.get('evidence', [])}
    candidates = [source for key, source in sources.items() if source['side'] == side and source['document'] in paths
        and (key in cited or source.get('method') == 'logical_table' and set(source.get('owner_sources', [])) & cited)]
    return sorted(candidates, key=lambda source: source.get('method') != 'logical_table')


def export_presentation(task, request, folder, paths):
    snapshot = make_snapshot(task, request)
    rows, sources = snapshot["conclusions"], snapshot["sources"]
    deck = TemplateDeck(snapshot)
    scope = "仅工程师已确认项" if request.scope == "confirmed" else "送审草稿，含待审核项"
    common = f"{scope} · {snapshot['created_at'][:10]} · {snapshot['digest'][:12]}"
    deck.add("cover", {"title": snapshot["title"], "subtitle": f"{snapshot['old_version']} → {snapshot['new_version']}",
        "body": f"{snapshot['condition']}\n{scope}，共{len(rows)}项解读；提交专家审阅", "source": common, "conclusion": "新旧版本的工程变化与待核对边界分别呈现"})
    topics = [topic for topic in TOPICS if any(row["topic"] == topic for row in rows)]
    directions = "本次主要涉及" + "、".join(TOPICS[topic] for topic in topics) + "。"
    # Build this export's overview from its effective, selected interpretations, not stale global AI prose.
    overview = directions + "\n\n" + "\n\n".join(slide_excerpt(row["summary"], row["title"]) for row in rows[:4])
    for index, part in enumerate(text_pages(overview, width=1408, points=16, lines=10)):
        deck.add("overview", {"title": "整体变化" + (f" · 续{index}" if index else ""),
            "lead": "本次修订涉及的工程主题与主要技术要求", "body": part, "source": common, "conclusion": directions})
    focus = []
    for point in task["interpretation"].get("highlights", []):
        for item in rows:
            if set(item.get("member_ids", [])) & set(point["member_ids"]) and item not in focus:
                focus.append(item)
    for item in focus[:6] or rows[:3]:
        params = parameter_rows(item, task.get("changes", []))
        chunks = [slide_excerpt(item["summary"], item["title"])]
        for index, part in enumerate(chunks):
            values = {"title": item["title"], "section": "重点变化 · " + STATUS[item["status"]],
                "body": part, "source": footer(item, snapshot), "impact": "工程关注见本项详情", "conclusion": item["title"]}
            if params:
                values.update(old=" ".join(params[0][1].splitlines()), new=" ".join(params[0][2].splitlines()))
                slide = deck.add("highlight", values, slide_notes(item, snapshot), conclusion_id=item["id"])
                for name in ("old", "new"):
                    shape = next(shape for shape in slide.shapes if shape.name == "ra:" + name)
                    for p in shape.text_frame.paragraphs:
                        for r in p.runs: r.font.size = Pt(24)
            else:
                candidates = cited_sources(item, sources, 'new', paths) if request.include_evidence else []
                if candidates:
                    ref = candidates[0]
                    quote = next((piece['quote'] for piece in item['evidence'] if piece['source_id'] == ref['id']), ref['text'][:180])
                    bitmap, region = source_image(ref, paths[ref['document']], quote)
                    notes = json.loads(slide_notes(item, snapshot)); notes['source_image'] = region
                    values['source'] = f"{ref['filename']} · {ref['number']} · PDF第{'、'.join(map(str, region.get('pages', [region['page']])))}页 · {region['kind']}"
                    values['impact'] = slide_excerpt(item.get('engineering_impact', ''), '完整工程关注及适用边界见附录')
                    deck.add('evidence', values, json.dumps(notes, ensure_ascii=False), image=bitmap, conclusion_id=item['id'])
                else:
                    deck.add("issues", values, slide_notes(item, snapshot), conclusion_id=item["id"])
    for topic in topics:
        members = [row for row in rows if row["topic"] == topic]
        outline = "\n\n".join(f"{index:02d}  {item['title']}（{STATUS[item['status']]}）" for index, item in enumerate(members, 1))
        for index, part in enumerate(text_pages(outline, lines=8)):
            deck.add("topic", {"title": TOPICS[topic] + (f" · 续{index}" if index else ""),
                "lead": f"本主题包含{len(members)}项解读，以下逐项说明变化与依据。", "body": part, "source": common, "conclusion": members[0]['title']})
    # Complete current readings remain editable in a clearly separated appendix.
    snapshot["appendix_start_slide"] = len(deck.presentation.slides) + 1
    for item in rows:
        notes = slide_notes(item, snapshot)
        caption = footer(item, snapshot)
        # Every current summary and engineering note stays editable and unabridged.
        narrative = item["summary"]
        if item.get("engineering_impact"): narrative += "\n\n工程关注：" + item["engineering_impact"]
        if item.get("review_note"): narrative += "\n\n工程师补充：" + item["review_note"]
        for index, part in enumerate(text_pages(narrative, points=16, lines=10)):
            slide = deck.add("issues", {"title": "附录 · " + item["title"], "conclusion": item["title"], "section": STATUS[item["status"]] + " · " + CLASSIFICATION[item["classification"]],
                "body": part, "source": caption}, notes, conclusion_id=item["id"])
        for finding in item["findings"]:
            old = text_pages(finding.get("old_requirement", ""), width=664, points=16, lines=7)
            new = text_pages(finding.get("new_requirement", ""), width=664, points=16, lines=7)
            for index in range(max(len(old), len(new))):
                deck.add("comparison", {"title": "附录 · " + finding["title"], "conclusion": finding["title"], "section": STATUS[item["status"]] + " · 新旧要求对照",
                    "old": old[index] if index < len(old) else "本页无续文",
                    "new": new[index] if index < len(new) else "本页无续文",
                    "impact": "具体变化与原文引文见本项说明和备注", "source": caption}, notes, conclusion_id=item["id"])
        params = parameter_rows(item, task.get("changes", []))
        cell_rows = []
        for row in params:
            parts = [text_pages(cell, width=480, points=16, lines=2) for cell in row]
            for index in range(max(map(len, parts))):
                cell_rows.append([part[index] if index < len(part) else "" for part in parts])
        for start in range(0, len(cell_rows), 3):
            deck.add("parameters", {"title": "附录 · " + item["title"], "conclusion": item["title"], "impact": "原文参数对照；当前工程师解读见本项说明页", "source": caption},
                notes, rows=[["参数 / 条件", "旧版原文", "新版原文"], *cell_rows[start:start + 3]], conclusion_id=item["id"])
        issues = list(item.get("unresolved", []))
        issues.extend("工程师疑问：" + (question.get("note") or question["reason"]) for question in snapshot["questions"] if question["conclusion_id"] == item["id"])
        if issues:
            for part in text_pages("\n\n".join(issues), lines=10):
                deck.add("issues", {"title": "附录 · 待核对 · " + item["title"], "conclusion": "待核对：" + item["title"], "body": part, "source": caption}, notes, conclusion_id=item["id"])
        if request.include_evidence:
            chosen = []
            for side in ("old", "new"):
                candidates = cited_sources(item, sources, side, paths)
                ref = candidates[0] if candidates else None
                if ref: chosen.append(ref)
            for ref in chosen:
                if not Path(paths[ref["document"]]).is_file():
                    raise HTTPException(409, "关联 PDF 原件缺失，补充原件后再导出含原页的 PPT")
                label = "旧版" if ref["side"] == "old" else "新版"
                quote = next((piece['quote'] for piece in item['evidence'] if sources.get(piece['source_id']) == ref), ref['text'][:180])
                bitmap, region = source_image(ref, paths[ref["document"]], quote)
                image_notes = json.loads(notes)
                image_notes["source_image"] = region
                # Flattened table OCR loses its columns. Keep the complete quote
                # in notes and show the reviewed requirement beside the original table.
                requirements = [finding.get(ref["side"] + "_requirement", "") for finding in item["findings"]
                    if any(piece["source_id"] in sources and sources[piece["source_id"]]["document"] == ref["document"]
                        and sources[piece["source_id"]]["page"] <= ref.get("end_page", ref["page"])
                        and sources[piece["source_id"]].get("end_page", sources[piece["source_id"]]["page"]) >= ref["page"]
                        for piece in finding.get("evidence", []))]
                body = "\n\n".join(dict.fromkeys(value for value in requirements if value)) or quote
                for index, part in enumerate(text_pages(body, width=430, points=16, lines=8)):
                    deck.add("evidence", {"title": "附录 · " + label + "原文依据 · " + item["title"], "conclusion": item["title"], "body": part,
                        "impact": "图示与表格取自实际原件，完整要求请结合原文核对。",
                        "source": f"{ref['filename']} · {ref['number']} · PDF第{'、'.join(map(str, region.get('pages', [region['page']])))}页 · {region['kind']}"},
                        json.dumps(image_notes, ensure_ascii=False), image=bitmap, conclusion_id=item["id"])
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    export_id = uuid4().hex
    output = folder / (export_id + ".pptx")
    deck.presentation.core_properties.title = snapshot["title"]
    deck.presentation.core_properties.subject = scope
    deck.presentation.save(output)
    snapshot["slides"] = deck.manifest
    snapshot["output_sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
    (folder / (export_id + ".json")).write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return output, snapshot
