"""Read versioned condition sheets with merged headers and condition rows."""

import re

from openpyxl import load_workbook

from .analysis import compact, declared_release


VERSION_HEADERS = {"法规代号", "法规版本"}
CONDITION_HEADERS = {"简称", "工况简称", "试验工况", "工况名称"}
FIELD_LABELS = {
    "车辆与壁障碰撞速度": {"试验碰撞速度"},
    "侧面碰撞试验速度": {"试验碰撞速度"},
    "壁障总质量": {"壁障总质量", "壁障质量", "台车总质量"},
}


def ciasi_name(value):
    key = compact(value).replace("-", "")
    return key.startswith(("ciasi", "中国保险汽车安全指数", "中保研"))


def ciasi_release(label, sheet_name):
    value = compact(label)
    bare = value.replace("(", "").replace(")", "")
    # Explicit codes override the sheet name, including other schemes on a C-IASI sheet.
    if ciasi_name(value) or (ciasi_name(sheet_name) and re.fullmatch(r"20\d{2}版?(?:20\d{2}年?修订版?)?", bare)):
        release = declared_release(value)
        if release[0]:
            return release
    return None


def locate_header(sheet, cell):
    for row in range(1, min(20, sheet.max_row) + 1):
        columns = range(1, min(sheet.max_column, 100) + 1)
        values = {col: compact(str(cell(row, col).value or "")) for col in columns}
        version = [col for col, value in values.items() if value in VERSION_HEADERS]
        condition = [col for col, value in values.items() if value in CONDITION_HEADERS]
        if len(version) == len(condition) == 1:
            labels = {}
            for header_row in range(max(1, row - 2), min(sheet.max_row, row + 1) + 1):
                for col in columns:
                    label = compact(str(cell(header_row, col).value or ""))
                    if label:
                        labels.setdefault(label, set()).add(col)
            return row, version[0], condition[0], labels
    return None


def versioned_workbook_targets(path, condition, fields, old_version, new_version):
    """Return None for simple tables, otherwise suggestions for a unique C-IASI row."""
    old_release = declared_release(old_version)
    new_release = declared_release(new_version)
    cases = {compact(condition)}
    if compact(condition) == "mpdb":
        cases.update({"mpdb", "ac-mpdb", "正面50%偏置碰撞", "正面50%偏置碰撞试验"})
    elif compact(condition) == "侧面碰撞":
        cases.update({"ac-mdb", "侧面碰撞试验"})
    matched = {"old": [], "new": []}
    versioned = False
    book = load_workbook(path, data_only=True, keep_links=False)
    try:
        for sheet in book.worksheets:
            anchors = {}
            for merged in sheet.merged_cells.ranges:
                if merged.min_row > 300 or merged.min_col > 100:
                    continue
                for row in range(merged.min_row, min(300, merged.max_row) + 1):
                    for col in range(merged.min_col, min(100, merged.max_col) + 1):
                        anchors[row, col] = (merged.min_row, merged.min_col)

            def cell(row, col):
                return sheet.cell(*anchors.get((row, col), (row, col)))

            header = locate_header(sheet, cell)
            if not header:
                continue
            versioned = True
            header_row, version_col, case_col, labels = header
            seen = set()
            for row in range(header_row + 1, min(sheet.max_row, 300) + 1):
                case = cell(row, case_col)
                if case.coordinate in seen or compact(str(case.value or "")) not in cases:
                    continue
                seen.add(case.coordinate)
                release = ciasi_release(str(cell(row, version_col).value or ""), sheet.title)
                side = "new" if release == new_release else "old" if release == old_release else ""
                if side:
                    matched[side].append((sheet.title, {
                        col: cell(row, col).coordinate for cols in labels.values() for col in cols
                    }, labels))
    finally:
        book.close()
    if not versioned:
        return None

    side = "new" if matched["new"] else "old"
    if len(matched[side]) != 1:
        message = "工况或版次行存在多个匹配，待人工定位" if matched[side] else "未找到同一 C-IASI 版次与工况"
        return {field: ("待映射", message) for field in fields}
    sheet_name, coordinates, labels = matched[side][0]
    suggestions = {}
    for field in fields:
        columns = set().union(*(labels.get(name, set()) for name in FIELD_LABELS.get(field, set()) | {compact(field)}))
        message = "核对试验参数列"
        if not columns and field == "壁障总质量":
            columns = labels.get("碰撞示意图", set())
            message = "人工核对并更新示意图中的壁障质量标注"
        if not columns and field == "壁障下表面距地高度":
            columns = labels.get("仿真壁障定位", set())
            message = "人工核对定位 Z 项与法规离地高度的口径"
        if len(columns) == 1:
            address = f"{sheet_name}!{coordinates[next(iter(columns))]}"
            if side == "old":
                message = "旧版参照，仅用于新增新版工况。 " + message
            suggestions[field] = (address, message)
        else:
            message = "匹配到多个列，待人工定位" if columns else "已识别的列中无对应字段"
            suggestions[field] = ("待映射", message)
    return suggestions
