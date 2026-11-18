"""Produce separate Excel and PowerPoint review drafts."""

from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR
from pptx.util import Inches, Pt

from .analysis import GROUPS, compact, group_coverage, source_checks, technical_files
from .workbook_layout import versioned_workbook_targets

TYPE = {"modified": "修改", "renumbered": "编号调整", "uncertain": "不确定",
        "extracted": "新版摘录", "unchanged": "文本一致", "added": "新增", "removed": "删除"}
REVIEW = {"pending": "待审核", "approved": "人工确认", "needs_edit": "需核验"}
SIDE_LABELS = {"old": "旧版", "new": "新版"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PARAMETER_COLUMNS = ["工况", "旧版", "新版", "字段", "旧值", "新值", "单位", "旧公差", "新公差", "适用条件",
                     "旧版出处", "新版出处", "状态", "工程师备注"]
PARAMETER_WIDTHS = [16, 15, 15, 30, 14, 14, 13, 17, 17, 32, 48, 48, 14, 40]


def citation(clause):
    if not clause:
        return ""
    span = str(clause["page"])
    if clause["end_page"] != clause["page"]:
        span += f"–{clause['end_page']}"
    return f"{clause['filename']} · {clause['number']} · PDF 第 {span} 页"


def review_explanation(change):
    explanation = change.get("reviewed_explanation")
    return change["note"] if explanation is None else explanation


def write_sheet(sheet, headings, rows, widths):
    sheet.append(headings)
    for row in rows:
        sheet.append([value[:32767] if isinstance(value, str) else value for value in row])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if cell.row == 1:
                cell.fill = PatternFill("solid", fgColor="173E42")
                cell.font = Font(bold=True, color="FFFFFF")
            elif cell.row % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F0F6F4")
        sheet.row_dimensions[row[0].row].height = 25 if row[0].row == 1 else 50


def workbook_locations(path, condition, fields):
    """Find exact, unique work condition rows and parameter columns."""
    if path is None or not fields:
        return {}
    conditions = {compact(condition)}
    if compact(condition) == "mpdb":
        conditions.update({"正面50%偏置碰撞", "正面50%偏置碰撞试验", "c-iasimpdb"})
    book = load_workbook(path, read_only=True, data_only=True)
    locations = {name: set() for name in fields}
    try:
        for sheet in book.worksheets:
            header = None
            for row_index, values in enumerate(
                sheet.iter_rows(max_row=min(sheet.max_row or 300, 300), max_col=min(sheet.max_column or 100, 100), values_only=True), 1
            ):
                values = [compact(str(value)) if value is not None else "" for value in values]
                key_columns = [i for i, value in enumerate(values) if value in {"工况", "试验工况", "碰撞工况", "工况名称"}]
                if len(key_columns) == 1:
                    header = (key_columns[0], [(name, i) for name in fields for i, value in enumerate(values) if value == compact(name)])
                    continue
                if header:
                    key, columns = header
                    if values[key] in conditions:
                        for name, column in columns:
                            locations[name].add(f"{sheet.title}!{get_column_letter(column + 1)}{row_index}")
    finally:
        book.close()
    return {name: next(iter(cells)) for name, cells in locations.items() if len(cells) == 1}


def parameter_row(task, change, field):
    return (task["condition"], task["old_version"], task["new_version"], field["name"], field["old"], field["new"],
            field["unit"], field["old_tolerance"], field["new_tolerance"], field["condition"], citation(change["old"]),
            citation(change["new"]), REVIEW[change["status"]], change["review_note"])


def spreadsheet(task, kind, workbook_path):
    book = Workbook()
    sheet = book.active
    meta = book.create_sheet("导出说明")
    workbook = next((d for d in task["documents"] if d["role"] == "workbook"), None)
    sample_workbook = workbook and workbook.get("is_sample")
    releases = []
    for document in task["documents"]:
        if document["role"] not in {"old", "new"}:
            continue
        side = "旧版来源" if document["role"] == "old" else "新版来源"
        edition = f"{document['detected_version']} 版" if document.get("detected_version") else "封面版次未识别"
        if revision := document.get("detected_revision"):
            edition += f" · {revision} 年修订"
        releases.append((side, f"{document['name']} · {edition}"))
    write_sheet(meta, ["项目", "内容"], [
        ("任务", task["title"]), ("工况", task["condition"]),
        ("版本", f"{task['old_version']} → {task['new_version']}"),
        ("文件性质", "审核草稿，供工程师核对与整理"),
        ("原工况表", workbook["name"] if workbook else "未上传"),
        *([("工况表用途", "照片联调样例，仅用于验证字段定位")] if sample_workbook else []),
        ("工况表 SHA-256", workbook.get("sha256", "") if workbook else ""),
        ("工作表", "、".join(workbook["sheets"]) if workbook else ""),
        ("字段映射", "按 C-IASI 版次和工况优先定位新版行。旧版仅作参照，图示和仿真定位由工程师复核。"),
        *releases,
    ], [22, 84])
    if kind == "diff":
        sheet.title = "法规差异清单"
        write_sheet(sheet,
            ["编号", "工况", "分组", "主题", "变化类型", "旧版条款", "新版条款", "旧版出处", "新版出处", "说明",
             "审核状态", "人工记录", "新版技术文件", "摘录需核对", "送审说明"],
            [(c["id"], task["condition"], GROUPS[c["group"]], c["topic"], TYPE[c["kind"]],
              (c["old"] or {}).get("text", ""), (c["new"] or {}).get("text", ""),
              citation(c["old"]), citation(c["new"]), c["note"] + ("\n模型候选：" + c["model_note"] if c.get("model_note") else ""),
              REVIEW[c["status"]], c["review_note"], "\n".join(
                  f"{code}《{title}》" if title else code for code, title in technical_files(c).items()
              ), "、".join(SIDE_LABELS[side] for side in source_checks(c)), review_explanation(c)) for c in task["changes"]],
            [9, 15, 22, 30, 15, 62, 62, 47, 47, 43, 14, 38, 37, 18, 50],
        )
        name = "法规差异清单_审核草稿.xlsx"
        parameters = [(c["id"], *parameter_row(task, c, field)) for c in task["changes"] for field in c["fields"]]
        if parameters:
            write_sheet(book.create_sheet("结构化参数"), ["编号", *PARAMETER_COLUMNS], parameters, [9, *PARAMETER_WIDTHS])
        if task.get("pair_history"):
            history = book.create_sheet("人工配对记录")
            write_sheet(history, ["时间", "结果编号", "旧版候选编号", "新版候选编号", "旧版出处", "新版出处", "旧版审核记录", "新版审核记录",
                                  "旧版送审说明", "新版送审说明"],
                [(entry["at"], entry["result_id"], entry["old"]["id"], entry["new"]["id"],
                  citation(entry["old"]["old"]), citation(entry["new"]["new"]),
                  entry["old"]["review_note"], entry["new"]["review_note"],
                  review_explanation(entry["old"]), review_explanation(entry["new"])) for entry in task["pair_history"]],
                [28, 12, 14, 14, 48, 48, 38, 38, 50, 50])
        if task.get("unpair_history"):
            history = book.create_sheet("解除配对记录")
            rows = []
            for entry in task["unpair_history"]:
                original = entry["original"]
                parameters = "\n".join(
                    f"{field['name']}：{field['old']} {field['old_tolerance']} → "
                    f"{field['new']} {field['new_tolerance']} {field['unit']} · {field['condition']}"
                    for field in original["fields"]
                )
                rows.append((entry["at"], original["id"], entry["old_id"], entry["new_id"],
                             original["topic"], citation(original["old"]), citation(original["new"]),
                             REVIEW[original["status"]], original["review_note"], parameters, review_explanation(original)))
            write_sheet(history, ["时间", "原编号", "拆分后旧版编号", "拆分后新版编号", "原主题", "旧版出处", "新版出处",
                                  "原审核状态", "原工程师记录", "原参数", "原送审说明"], rows,
                        [28, 12, 15, 15, 30, 48, 48, 14, 38, 48, 50])
    else:
        sheet.title = "工况参数更新建议"
        coverage = group_coverage(task["changes"])
        comparable_groups = coverage["old"] & coverage["new"]
        approved = [c for c in task["changes"]
                    if c["status"] == "approved" and c["group"] in comparable_groups
                    and c["kind"] in {"modified", "added", "removed"}]
        fields = {f["name"] for c in approved for f in c["fields"]}
        targets = versioned_workbook_targets(workbook_path, task["condition"], fields, task["old_version"], task["new_version"]) if workbook_path and fields else None
        if targets is None:
            locations = workbook_locations(workbook_path, task["condition"], fields)
            targets = {field: (address, "简表位置，待核对版本") for field, address in locations.items()}
        rows = []
        for c in approved:
            for f in c["fields"]:
                address, guidance = targets.get(f["name"], ("待映射", "请结合正式工况表核对"))
                if sample_workbook:
                    guidance = f"照片联调样例。{guidance}"
                rows.append((*parameter_row(task, c, f), address, guidance))
        if not rows:
            raise ValueError("先确认至少一条含结构化参数的变化，再导出工况更新建议。")
        write_sheet(sheet, [*PARAMETER_COLUMNS, "工况表位置", "处理建议"], rows, [*PARAMETER_WIDTHS, 20, 43])
        name = "工况参数更新建议_审核草稿.xlsx"
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue(), name, XLSX


def textbox(slide, x, y, w, h, text, size, color, bold=False):
    frame = slide.shapes.add_textbox(x, y, w, h).text_frame
    frame.word_wrap = True
    frame.text = text
    for paragraph in frame.paragraphs:
        paragraph.font.name = "Microsoft YaHei"
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = RGBColor.from_string(color)


def short_text(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def parameter_side(change, field, side):
    clause = change[side]
    value = short_text(f"{field[side]} {field['unit']}", 25) if field[side] else "值未记录"
    tolerance = short_text(field[f"{side}_tolerance"], 18)
    source = f"{clause['number']} · PDF 第 {clause['page']} 页" if clause else "无对应原文"
    return f"{value}\n{'公差 ' + tolerance if tolerance else '公差未记录'}\n{source}"


def parameter_table(slide, parameters, width, height):
    rows = [("条目与参数", "旧版", "新版", "适用条件")]
    for change, field in parameters:
        review = "工作台已确认" if change["status"] == "approved" else REVIEW[change["status"]]
        rows.append((f"#{change['id']}  {short_text(field['name'], 21)}\n{review}",
                     parameter_side(change, field, "old"), parameter_side(change, field, "new"),
                     short_text(field["condition"], 45) or "未填写"))
    table_width = int(width * .89)
    table = slide.shapes.add_table(len(rows), 4, int(width * .055), int(height * .29),
                                   table_width, int(height * .58)).table
    for column, ratio in zip(table.columns, (.24, .21, .21, .34)):
        column.width = int(table_width * ratio)
    font_size = 12 if width >= Inches(12) else 10
    for index, row in enumerate(rows):
        table.rows[index].height = int(height * (.061 if index == 0 else .14))
        for cell, value in zip(table.rows[index].cells, row):
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string("173E42" if index == 0 else "FFFFFF" if index % 2 else "EDF5F2")
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text = value
            cell.text_frame.word_wrap = True
            for paragraph in cell.text_frame.paragraphs:
                paragraph.font.name = "Microsoft YaHei"
                paragraph.font.size = Pt(font_size)
                paragraph.font.bold = index == 0
                paragraph.font.color.rgb = RGBColor.from_string("FFFFFF" if index == 0 else "243F42")


def appendix_sources(change):
    sources = []
    for side, label in (("old", "旧"), ("new", "新")):
        clause = change[side]
        sources.append(f"{label} {clause['number']} · PDF 第 {clause['page']} 页" if clause else f"{label} 无对应证据")
    if references := technical_files(change):
        sources.append(f"核对 {'、'.join(references)}")
    if checks := source_checks(change):
        sources.append(f"{'、'.join(SIDE_LABELS[side] for side in checks)}摘录需核对")
    return f"{GROUPS[change['group']]}　{' / '.join(sources)}"


def brief(task, template):
    ppt = Presentation(template) if template else Presentation()
    if not template:
        ppt.slide_width, ppt.slide_height = Inches(13.333), Inches(7.5)
    layout = min(ppt.slide_layouts, key=lambda candidate: len(candidate.placeholders))
    width, height = ppt.slide_width, ppt.slide_height

    def page(title, label):
        slide = ppt.slides.add_slide(layout)
        for placeholder in list(slide.placeholders):
            placeholder.element.getparent().remove(placeholder.element)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = RGBColor.from_string("F7FAF8")
        textbox(slide, int(width * .055), int(height * .055), int(width * .89), int(height * .07), label, 13, "46706D", True)
        textbox(slide, int(width * .055), int(height * .13), int(width * .89), int(height * .15), title, 29, "13383B", True)
        return slide

    candidates = [c for c in task["changes"]
                  if c["kind"] not in {"unchanged", "renumbered"} or c["status"] != "pending" or c["fields"] or source_checks(c)]
    confirmed = [c for c in candidates if c["status"] == "approved"]
    pending = sorted((c for c in candidates if c["status"] != "approved"),
                     key=lambda c: (c["status"] != "needs_edit", not bool(c["fields"])))
    ordered = confirmed + pending
    details = ordered[:8]
    review_appendix, index = [], []
    for change in ordered[8:]:
        if change["status"] == "approved" or change["review_note"].strip() or change.get("reviewed_explanation"):
            review_appendix.append(change)
        else:
            index.append(change)
    parameters = [(c, field) for c in ordered for field in c["fields"]]
    slide = page(task["title"], "法规解读送审草稿")
    template_doc = next((doc for doc in task["documents"] if doc["role"] == "template"), None)
    template_label = f"模板来源　{short_text(template_doc['name'], 75)}\n" if template_doc else ""
    textbox(slide, int(width * .055), int(height * .35), int(width * .89), int(height * .5),
            f"{task['old_version']} → {task['new_version']}\n工况　{task['condition']}\n"
            f"{template_label}"
            f"工作台已确认 {len(confirmed)} 项　其余待审阅 {len(pending)} 项\n"
            f"正文对照 {len(details)} 项　附录 {len(review_appendix) + len(index)} 项\n"
            f"结构化参数 {len(parameters)} 项\n"
            "供工程师整理并交专家审核，完整原文和记录见法规差异清单。", 20, "264D50")
    for c in details:
        review = "工作台已确认" if c["status"] == "approved" else REVIEW[c["status"]]
        slide = page(c["topic"], f"送审草稿 · #{c['id']} · {review} / {GROUPS[c['group']]} / {TYPE[c['kind']]}")
        checks = source_checks(c)
        for i, side in enumerate(("old", "new")):
            clause = c[side]
            text = (clause or {}).get("text", "未建立该版本对应关系")
            if side in checks:
                text = "此摘录含未识别字符，请核对 PDF 原页。"
            text = short_text(text, 164 if width >= Inches(12) else 118)
            if text.endswith("…"):
                text += "（全文见 PDF）"
            label = "旧版" if side == "old" else "新版"
            x = int(width * (.055 + .46 * i))
            textbox(slide, x, int(height * .28), int(width * .42), int(height * .07), label, 17, "16766F", True)
            textbox(slide, x, int(height * .35), int(width * .42), int(height * .24), text, 13, "243F42")
            textbox(slide, x, int(height * .60), int(width * .42), int(height * .09), citation(clause), 11, "546B6D")
        if c["fields"]:
            textbox(slide, int(width * .055), int(height * .69), int(width * .89), int(height * .05),
                    "数值、公差和适用条件见参数对照表", 11, "16766F", True)
        explanation = review_explanation(c)
        if references := technical_files(c):
            explanation = f"核对 {'、'.join(references)}。{explanation}"
        if explanation.strip():
            textbox(slide, int(width * .055), int(height * .75), int(width * .89), int(height * .12),
                    f"变化说明　{short_text(explanation, 140)}", 12, "264D50")
        if c["review_note"].strip():
            textbox(slide, int(width * .055), int(height * .87), int(width * .89), int(height * .11),
                    f"工程师记录　{short_text(c['review_note'], 110)}", 12, "264D50")
    for start in range(0, len(parameters), 4):
        slide = page("工况参数对照", f"送审草稿 · 参数 {start // 4 + 1} / {(len(parameters) + 3) // 4}")
        parameter_table(slide, parameters[start:start + 4], width, height)
        textbox(slide, int(width * .055), int(height * .93), int(width * .89), int(height * .045),
                "按编号查差异 Excel 的「结构化参数」页，查看完整字段、文件名和工程师备注。", 10, "546B6D")
    for start in range(0, len(review_appendix), 2):
        slide = page("补充审核条款", f"送审草稿 · 附录 {start // 2 + 1} / {(len(review_appendix) + 1) // 2}")
        for offset, c in enumerate(review_appendix[start:start + 2]):
            y = .26 + offset * .32
            state = "工作台已确认" if c["status"] == "approved" else REVIEW[c["status"]]
            title = f"#{c['id']}  {short_text(c['topic'], 38)}  ·  {state} / {TYPE[c['kind']]}"
            textbox(slide, int(width * .055), int(height * y), int(width * .89), int(height * .05), title, 14, "13383B", True)
            textbox(slide, int(width * .055), int(height * (y + .05)), int(width * .89), int(height * .065),
                    appendix_sources(c), 11, "546B6D")
            if explanation := short_text(review_explanation(c), 140):
                textbox(slide, int(width * .055), int(height * (y + .119)), int(width * .89), int(height * .093),
                        f"变化说明　{explanation}", 11, "264D50")
            if note := short_text(c["review_note"], 110):
                textbox(slide, int(width * .055), int(height * (y + .215)), int(width * .89), int(height * .09),
                        f"工程师记录　{note}", 11, "264D50")
        textbox(slide, int(width * .055), int(height * .92), int(width * .89), int(height * .05),
                "按编号回查法规差异 Excel，可查看原文和完整审核记录。", 10, "546B6D")
    for start in range(0, len(index), 6):
        slide = page("候选条款索引", f"送审草稿 · 附录 {start // 6 + 1} / {(len(index) + 5) // 6}")
        for offset, c in enumerate(index[start:start + 6]):
            y = int(height * (.26 + offset * .105))
            state = "工作台已确认" if c["status"] == "approved" else REVIEW[c["status"]]
            title = f"#{c['id']}  {c['topic'][:43]}  ·  {state} / {TYPE[c['kind']]}"
            textbox(slide, int(width * .055), y, int(width * .89), int(height * .045), title, 14, "13383B", True)
            textbox(slide, int(width * .055), y + int(height * .043), int(width * .89), int(height * .045),
                    appendix_sources(c), 11, "546B6D")
        textbox(slide, int(width * .055), int(height * .92), int(width * .89), int(height * .05),
                "按编号回查法规差异 Excel 可定位完整文件名、原文和审核记录。", 10, "546B6D")
    stream = BytesIO()
    ppt.save(stream)
    return stream.getvalue(), "法规解读草稿.pptx", PPTX


def export(task, kind, paths):
    if kind == "brief":
        return brief(task, paths.get("template"))
    return spreadsheet(task, kind, paths.get("workbook"))
