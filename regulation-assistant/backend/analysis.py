"""Read scoped PDF clauses and propose traceable, reviewable matches."""

import re
import subprocess
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf as fitz


@dataclass
class Clause:
    document: str
    filename: str
    group: str
    number: str
    key: str
    page: int
    end_page: int
    text: str


@dataclass(frozen=True)
class AutomaticScope:
    condition: str
    covers: dict[str, str]
    rating_number: str
    rating_title: str
    rating_group: str
    appendices: dict[str, str]
    bounded_roots: dict[str, str] = field(default_factory=dict)


AUTOMATIC_SCOPES = {
    "mpdb": AutomaticScope(
        "MPDB", {"正面50%偏置碰撞试验规程": "test", "正面50%偏置碰撞评价规程": "rating",
                 r"乘员膝部保护(?:动态)?试验规程": "knee"},
        "4.2", "正面50%偏置碰撞评价", "rating", {"D": "test", "E": "knee"},
    ),
    "side_impact": AutomaticScope(
        "侧面碰撞", {"侧面碰撞试验规程": "side_test", "侧面碰撞评价规程": "side_rating"},
        "4.3", "侧面碰撞评价", "side_rating", {"F": "side_test"},
    ),
    "roof_strength": AutomaticScope(
        "顶压（车顶强度）", {"车顶强度试验规程": "roof_test", "车顶强度评价规程": "roof_rating"},
        "4.4.1", "车顶强度评价", "roof_rating", {"G": "roof_test"}, {"roof_test": "G.1"},
    ),
}


HEADING = re.compile(r"^\s*((?:[A-Z]\s*\.\s*)?\d+(?:\s*\.\s*\d+)*)(?:\s+|(?=[\u3400-\u9fff]))(.+)")
APPENDIX = re.compile(r"^附录([A-Z])(?:[（(]|$)")
REFERENCE_CONTINUATION = re.compile(r"^(?:所示|节(?:中|的|调整|和|、|[，。]))")
EXCLUDED = re.compile(r"车外行人安全|车辆辅助安全|耐撞性与维修经济性|新能源汽车专项|PedestrianSafetyIndex|VehicleAssistantSafetyIndex", re.I)
GROUPS = {"test": "试验规程", "rating": "评价规程", "knee": "膝部保护动态试验",
          "side_test": "侧面碰撞试验规程", "side_rating": "侧面碰撞评价规程",
          "roof_test": "车顶强度试验规程", "roof_rating": "车顶强度评价规程", "manual": "指定被动安全范围"}
MPDB_PARAMETERS = {
    "6.1.1": ("壁障总质量",),
    "6.1.2": ("重心横向偏差", "重心距前轴向后", "重心距地面"),
    "6.1.3": ("壁障前表面至台车重心",),
    "6.1.4": ("壁障下表面距地高度",),
    "6.1.5": ("壁障外侧边缘至纵向中心线",),
    "6.1.6": ("台车轮距",),
    "6.1.7": ("台车轴距",),
    "6.1.8": ("接口平板宽度", "接口平板高度"),
    "6.4": ("车辆与壁障碰撞速度",),
    "6.5": ("驾驶员侧重叠率",),
}
PARAMETERS = {"test": MPDB_PARAMETERS, "side_test": {"6.3": ("侧面碰撞试验速度",)}}
PARAMETER_CONDITIONS = {"test": "MPDB 驾驶员侧正面 50% 偏置碰撞", "side_test": "AC-MDB 驾驶员侧碰撞"}
MEASURE = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>km/h|kg|mm|%)\s*(?:±\s*(?P<tolerance>\d+(?:\.\d+)?)\s*(?P<tol_unit>km/h|kg|mm|%)?)?")
TECHNICAL_FILE = re.compile(r"(?<![A-Z])TD\s*(\d{3})(?!\d)(?:\s*《([^》]{1,100})》)?", re.I)
TEXT_DIFF_TOKEN = re.compile(r"[-−]?\d+(?:[.．]\d+)?|[A-Za-zＡ-Ｚａ-ｚ]+|[^\s]")
TEXT_DIFF_LIMIT = 4000
# U+F06C is the visible Wingdings list bullet in the archived CIASI PDFs.
# Its presence does not mean a physical formula failed extraction.
UNRECOGNIZED_GLYPH = re.compile(r"(?!\uf06c)[\ufffd\ue000-\uf8ff\U000f0000-\U0010fffd]")
MPDB_INTRUSION_TITLE = "壁障侵入深度"
MPDB_INTRUSION_NUMBERS = {"4.2.3", "4.2.4.2.2.3"}
MPDB_INTRUSION_INLINE = re.compile(r"(?<=。)[ \t]*(?=\d+(?:[ \t]*\.[ \t]*\d+)+[ \t]+壁障侵入深度[ \t]*$)", re.M)
MPDB_INTRUSION_RULE = re.compile(r"穿透深度达到(\d+)mm的面积大于(\d+)mm×(\d+)mm,即连续单元数大于(\d+)个")
GRADE_LIMITS = r"(?:≤\d+(?:\.\d+)?){3}>\d+(?:\.\d+)?"
MPDB_COMPATIBILITY_TABLE = re.compile(
    r"评价对象评价指标优秀良好一般较差"
    rf"变形量标准偏差sd\(mm\)(?P<sd>{GRADE_LIMITS})"
    r"壁障蜂窝铝侵入深度大于\d+mm的连续单元数\(每一单元≤\d+>\d+大小为(?P<width>\d+)mm[x×](?P<height>\d+)mm\)"
    rf"壁障台车台车olc\(g\)(?P<olc>{GRADE_LIMITS})"
)


def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def declared_release(label):
    label = compact(label)
    revision = re.search(r"(20\d{2})年?修订", label)
    edition = re.search(r"20\d{2}", label[:revision.start()] if revision else label)
    return edition[0] if edition else None, revision[1] if revision else None


def technical_files(change):
    """Read external TD citations from the new clause, without inferring their requirements."""
    text = unicodedata.normalize("NFKC", (change["new"] or {}).get("text", ""))
    references = {}
    for match in TECHNICAL_FILE.finditer(text):
        code = f"TD {match[1]}"
        title = re.sub(r"\s*\n\s*", "", match[2]).strip() if match[2] else ""
        references[code] = references.get(code) or title
    return references


def source_checks(change):
    return [side for side in ("old", "new") if UNRECOGNIZED_GLYPH.search((change[side] or {}).get("text", ""))]


def pages_from_pdf(path):
    try:
        run = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
            capture_output=True, timeout=100, check=True,
        )
    except FileNotFoundError:
        with fitz.open(path) as pdf:
            return [p.get_text(sort=True) for p in pdf]
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError("PDF 文本解析失败，请检查文档是否加密或损坏。") from exc
    return run.stdout.decode("utf-8", errors="replace").split("\f")[:-1]


def parse_document(document, path: Path, scope):
    pages = pages_from_pdf(path)
    if not pages or not any(compact(p) for p in pages[:4]):
        raise ValueError(f"{document['name']} 缺少可提取的首页文本，需要 OCR 或人工整理。")
    cover = compact(pages[0])
    if EXCLUDED.search(cover):
        raise ValueError(f"{document['name']} 超出车内乘员被动安全范围。")
    version = re.search(r"(20\d{2})版(?:\(?(20\d{2})年?修订)?", cover)
    if version:
        document["detected_version"] = version[1]
        if version[2]:
            document["detected_revision"] = version[2]
    profile = AUTOMATIC_SCOPES.get(scope)
    merged = bool(profile and "车内乘员安全指数" in cover and "测试评价规程" in cover)
    group = ""
    if profile:
        group = next((name for pattern, name in profile.covers.items() if re.search(pattern, cover)), "")
        if not (merged or group):
            raise ValueError(f"{document['name']} 无法识别为 C-IASI {profile.condition} 范围内的规程。")
    else:
        if not ("车内乘员安全" in cover or "vehicleoccupantsafety" in cover):
            raise ValueError(f"{document['name']} 首页未识别为车内乘员安全文件。")
        group = "manual"
    allowed_pages = document.get("pages")
    section_roots = document.get("section_roots", [])
    if allowed_pages and allowed_pages[1] > len(pages):
        raise ValueError(f"{document['name']} 的页码范围超过文档页数。")
    sections = []
    current = None
    started = scope == "manual" and not section_roots
    active = group
    empty_pages = []
    prefixes = {group: letter + "." for letter, group in profile.appendices.items()} if merged else {}
    rating_prefix = profile.rating_number + "." if merged else ""
    for page, page_text in enumerate(pages, 1):
        if allowed_pages and not allowed_pages[0] <= page <= allowed_pages[1]:
            continue
        if not compact(page_text):
            if active and started:
                empty_pages.append(page)
            continue
        if scope == "mpdb" and active == "rating":
            # The PDF fallback can put this heading on the previous formula's last line.
            page_text = MPDB_INTRUSION_INLINE.sub("\n", page_text)
        for raw in page_text.splitlines():
            line = raw.strip()
            clean = compact(line)
            if not line or re.fullmatch(r"[IVX]+|\d+|CIASI[-\w.]+", line):
                continue
            if re.search(r"[.．…]{4,}", line):
                continue
            appendix = APPENDIX.match(clean.upper())
            if merged and appendix:
                active = profile.appendices.get(appendix[1], "")
                started = bool(active) and active not in profile.bounded_roots
                current = None
                continue
            heading = HEADING.match(raw)
            if heading:
                number = re.sub(r"\s+", "", heading[1])
                body = heading[2].strip()
                if current and REFERENCE_CONTINUATION.match(body):
                    heading = None
                # A standalone numeric table cell is not a clause heading.
                if "." not in number and (not re.fullmatch(r"[1-9]", number) or len(raw) - len(raw.lstrip()) > 2 or not re.match(r"[\u3400-\u9fff]", body)):
                    heading = None
                if merged:
                    root = profile.bounded_roots.get(active)
                    if heading and root:
                        if number == root or number.startswith(root + "."):
                            started = True
                        elif number.startswith(root.split(".")[0] + "."):
                            active, started, current = "", False, None
                            continue
                    in_rating = number == profile.rating_number or number.startswith(rating_prefix)
                    if heading and number == profile.rating_number and compact(body).startswith(profile.rating_title):
                        active, started, current = profile.rating_group, True, None
                    elif heading and active == profile.rating_group and not in_rating:
                        if re.fullmatch(r"[1-9](?:\.\d+)+", number) and number.startswith("4."):
                            active, started, current = "", False, None
                    if active in prefixes and not number.startswith(prefixes[active]):
                        heading = None
                    elif active == profile.rating_group and not in_rating:
                        heading = None
                elif not started and heading and number == "1" and (compact(body).startswith("简介") or group == "roof_rating"):
                    started = True
                if heading and section_roots:
                    if not any(number == root or number.startswith(root + ".") for root in section_roots):
                        started, current = False, None
                        continue
                    started = True
                if heading and active and started:
                    key = number
                    if merged:
                        key = number.removeprefix(prefixes.get(active, rating_prefix))
                        if number == profile.rating_number:
                            key = "overview"
                    elif scope == "manual":
                        key = re.sub(r"^[A-Z]\.", "", number)
                    if active == "rating" and number in MPDB_INTRUSION_NUMBERS and compact(body) == MPDB_INTRUSION_TITLE:
                        key = MPDB_INTRUSION_TITLE
                    current = Clause(document["id"], document["name"], active, number, key, page, page, body)
                    sections.append(current)
                    continue
            if active and started and not current and scope == "manual" and not section_roots:
                current = Clause(document["id"], document["name"], active, f"页 {page}", f"page-{page}", page, page, "")
                sections.append(current)
            if current and active and started:
                current.text = (current.text + "\n" + line).lstrip("\n")
                current.end_page = page
        if scope == "manual" and current and current.key.startswith("page-"):
            current = None
    if not sections:
        raise ValueError(f"{document['name']} 所选范围内未找到可比较的条文。")
    return sections, empty_pages


def comparable(text):
    text = compact(text)
    # Clause and illustration numbering varies independently of the requirements.
    return re.sub(r"([图表])(?:[a-z]\.)?\d+(?:[-.、~～]\d+)*", r"\1#", text)


def similarity(a, b):
    return SequenceMatcher(None, comparable(a)[:750], comparable(b)[:750]).ratio()


def marked_parts(text, tokens, ranges):
    parts = []
    cursor = 0
    for start, end in ranges:
        if start == end:
            continue
        left, right = tokens[start].start(), tokens[end - 1].end()
        if left > cursor:
            parts.append({"text": text[cursor:left], "changed": False})
        parts.append({"text": text[left:right], "changed": True})
        cursor = right
    if cursor < len(text):
        parts.append({"text": text[cursor:], "changed": False})
    return parts


def text_diff(old, new):
    """Mark text differences while keeping the original excerpt and its whitespace."""
    if not old or not new:
        return {"status": "unavailable"}
    if UNRECOGNIZED_GLYPH.search(old) or UNRECOGNIZED_GLYPH.search(new):
        return {"status": "source_check"}
    if max(len(old), len(new)) > TEXT_DIFF_LIMIT:
        return {"status": "too_long"}
    left, right = (list(TEXT_DIFF_TOKEN.finditer(text)) for text in (old, new))
    before, after = ([unicodedata.normalize("NFKC", token[0]) for token in tokens] for tokens in (left, right))
    if before == after:
        return {"status": "same"}
    ranges = [(a, b, c, d) for op, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
              if op != "equal"]
    return {
        "status": "changed",
        "old": marked_parts(old, left, ((a, b) for a, b, _, _ in ranges)),
        "new": marked_parts(new, right, ((c, d) for _, _, c, d in ranges)),
    }


def same_opening(a, b):
    # PDF line wraps can differ even when the opening requirement is the same.
    pattern = r"(.{12,80}?)[,。;:]"
    left = re.match(pattern, comparable(a))
    right = re.match(pattern, comparable(b))
    return bool(left and right and left[1] == right[1])


def measurements(clause, field_count):
    if not clause:
        return []
    body = unicodedata.normalize("NFKC", clause.text)
    if clause.key == "6.1.2":
        # The first dimension is itself a signed deviation, without a nominal.
        body = re.sub(r"中垂面\s*±\s*(\d+)\s*mm", r"中垂面 0 mm ±\1 mm", body, count=1)
    if clause.key == "6.4":
        body = body.split("测速")[0]
    matches = list(MEASURE.finditer(body))
    if len(matches) != field_count:
        return []
    return [m.groupdict() for m in matches]


def fields_for(old, new):
    current = new or old
    names = PARAMETERS.get(current.group, {}).get(current.key, ())
    if not names or not old or not new or old.key != new.key:
        return []
    left, right = measurements(old, len(names)), measurements(new, len(names))
    if not left or not right:
        return []
    return [
        {"name": name, "old": left[i]["value"], "new": right[i]["value"], "unit": right[i]["unit"],
         "old_tolerance": tolerance(left[i]), "new_tolerance": tolerance(right[i]),
         "condition": PARAMETER_CONDITIONS[current.group]}
        for i, name in enumerate(names)
        if left[i]["unit"] == right[i]["unit"]
        and (float(left[i]["value"]) != float(right[i]["value"]) or tolerance(left[i]) != tolerance(right[i]))
    ]


def tolerance(measure):
    if not measure["tolerance"]:
        return ""
    return f"±{measure['tolerance']} {measure['tol_unit'] or measure['unit']}"


def topic_for(clause):
    if names := PARAMETERS.get(clause.group, {}).get(clause.key):
        return " / ".join(names)
    line = clause.text.split("\n", 1)[0]
    return re.split(r"[。；，：]", line, maxsplit=1)[0][:42]


def group_coverage(changes):
    return {side: {item["group"] for item in changes if item[side]} for side in ("old", "new")}


def compatibility_note(left, right):
    def grades(metric):
        return " → ".join("/".join(re.findall(r"[≤>]\d+(?:\.\d+)?", table[metric])) for table in (left, right))

    return (f"按优秀/良好/一般/较差排列。SD(mm) {grades('sd')}；OLC(g) {grades('olc')}。"
            f"壁障单元尺寸 {left['width']}×{left['height']} → {right['width']}×{right['height']} mm。")


def mpdb_requirement_note(old, new):
    if old.group != "test" or new.group != "test" or old.key != new.key:
        return ""
    before, after = compact(old.text), compact(new.text)
    if new.key == "3.3":
        pattern = r"thor50th假人每(\d+)次试验后"
        left, right = re.search(pattern, before), re.search(pattern, after)
        if left and right and left[1] != right[1]:
            return f"THOR 50th 假人的定期标定间隔由每 {left[1]} 次试验后改为每 {right[1]} 次试验后。请核对假人标定台账和试验计划，异常测量或损伤后的重新标定要求需同时回查原文。"
    if new.key == "7.3.2.8":
        pattern = r"以(\d+)mm为边长的等距网格,共计(\d+)点"
        left, right = re.search(pattern, before), re.search(pattern, after)
        if left and right and left.groups() != right.groups():
            return f"壁障表面的等距扫描网格边长由 {left[1]} mm 调整为 {right[1]} mm，测量点数由 {left[2]} 点调整为 {right[2]} 点。请核对扫描网格和点云输出设置。"
    if new.key in {"7.1.1", "7.1.2"}:
        pattern = r"传感器的采样频率为(\d+(?:\.\d+)?)khz"
        left, right = re.search(pattern, before), re.search(pattern, after)
        if right and not left:
            subject = "车辆传感器" if new.key == "7.1.1" else "THOR 50th 假人传感器"
            return f"新版在本条明确{subject}的采样频率为 {right[1]} kHz，旧版对应条款未列出该频率。请结合测量参数表核对数据采集设置。"
    if new.key == "7.7":
        old_action = "试验后,可以按照制造厂商规定的方式将电能从高压系统中完全释放"
        new_action = "随后,按照制造厂商规定的方式将电能从高压系统中完全释放"
        if old_action in before and new_action in after:
            return "高压系统电能释放的表述由“试验后，可以按照制造厂商规定的方式”改为“随后，按照制造厂商规定的方式”。请核对温度监测与电能释放的执行顺序及试后处置记录。"
    if new.key == "7.9.1":
        if "垂直往外拉≤400n,车门不应开启" in before and "400n" not in after and "车门是否已开启" in after:
            return "旧版本条包含用拉压力计垂直向外拉 ≤400 N、车门不应开启的检查步骤，新版对应条款未保留该步骤，仍要求检查碰撞侧车门开启状态及非碰撞侧车门正常开启。请结合完整车门章节核对适用要求。"
    reference_topics = {"3.7.2": ("003", "儿童约束系统选型"), "3.7.3": ("003", "儿童约束系统选型"),
                        "6.1": ("012", "AC-MPDB 壁障各分块刚度通道"), "7.4": ("002", "假人空间位置测量")}
    if new.key in reference_topics:
        code, topic = reference_topics[new.key]
        reference = re.search(rf"td{code}《([^》]+)》", after)
        if reference and f"td{code}" not in before:
            return f"新版将{topic}的具体要求指向技术文件 TD {code}《{reference[1]}》。请核对该附件正文后整理工程要求，条款引用可用于定位附件。"
    return ""


def candidate(old, new, method, has_counterpart=True):
    current = new or old
    damaged = any(UNRECOGNIZED_GLYPH.search(clause.text) for clause in (old, new) if clause)
    fields = [] if damaged else fields_for(old, new)
    is_compatibility = (old and new and current.group == "rating" and old.key == new.key == "4.2"
                        and topic_for(old) == topic_for(new) == "车辆兼容性评定")
    tables = [MPDB_COMPATIBILITY_TABLE.search(compact(clause.text)) for clause in (old, new)] if is_compatibility else []
    if not (old and new):
        kind = "uncertain"
        if has_counterpart:
            note = "未找到可靠的另一版本对应条款，请核对新增、删除或迁移。"
        elif new:
            kind, method = "extracted", "新版摘录"
            note = "缺少同组旧版规程，仅摘录新版原文。"
        else:
            method = "资料待补齐"
            note = "缺少同组新版规程，待补充资料后比较。"
    elif damaged:
        kind = "uncertain"
        note = "摘录含未识别字符，请核对 PDF 原页后判断差异。"
    elif tables and not all(tables):
        kind = "uncertain"
        note = "未能完整读取车辆兼容性评级表，请核对 PDF 原页的评级顺序与限值。"
    elif comparable(old.text) == comparable(new.text):
        kind = "renumbered" if old.number != new.number else "unchanged"
        note = "提取文本一致，条款编号变化。" if kind == "renumbered" else "提取文本一致，仍可查看原文。"
    else:
        kind = "modified" if method != "模糊匹配" else "uncertain"
        note = "识别到同一参数的新旧数值或公差差异。" if fields else "对应条文的提取文本不同，请结合原文确认技术含义。"
        if requirement_note := mpdb_requirement_note(old, new):
            note = requirement_note
        if tables:
            note = compatibility_note(*tables)
        if current.group == "rating" and old.key == new.key == MPDB_INTRUSION_TITLE:
            left, right = (MPDB_INTRUSION_RULE.search(compact(clause.text)) for clause in (old, new))
            if left and right:
                note = (f"击穿判定深度由 {left[1]} mm 调整为 {right[1]} mm，连续单元数由大于 {left[4]} 个"
                        f"调整为大于 {right[4]} 个。面积条件为旧版大于 {left[2]} mm × {left[3]} mm、"
                        f"新版大于 {right[2]} mm × {right[3]} mm。请核对评价规程原页。")
        if current.group == "test" and current.key in {"6.4", "6.5"} and not fields:
            a, b = measurements(old, 1), measurements(new, 1)
            if a and b and float(a[0]["value"]) == float(b[0]["value"]) and a[0]["unit"] == b[0]["unit"] and tolerance(a[0]) == tolerance(b[0]):
                note = "提取到的名义值与公差一致；条文文字变化请结合原文核对。"
        if method == "模糊匹配":
            note = "按文本相似度建议对应关系，待确认后再判断变化类型。"
    return {
        "group": current.group, "topic": topic_for(current), "kind": kind,
        "old": asdict(old) if old else None, "new": asdict(new) if new else None,
        "method": method, "note": note, "fields": fields, "status": "pending",
        "review_note": "", "revision": 0,
    }


def compare(old, new):
    output = []
    for group in dict.fromkeys(c.group for c in new + old):
        left = [c for c in old if c.group == group]
        right = [c for c in new if c.group == group]
        old_keys = Counter(c.key for c in left)
        new_keys = Counter(c.key for c in right)
        available = set(range(len(left)))
        remaining = []
        for n in right:
            matches = [i for i in sorted(available) if left[i].key == n.key]
            if len(matches) != 1:
                remaining.append(n)
                continue
            i = matches[0]
            old_clause = left[i]
            if (n.key in PARAMETERS.get(n.group, {})
                    or similarity(old_clause.text.split("\n")[0], n.text.split("\n")[0]) >= 0.72):
                method = "条款号与主题"
            elif ("." in n.key and old_keys[n.key] == new_keys[n.key] == 1
                  and same_opening(old_clause.text, n.text)):
                method = "条款号与句首"
            else:
                remaining.append(n)
                continue
            available.remove(i)
            output.append(candidate(old_clause, n, method))
        for n in remaining:
            ranked = sorted(
                ((similarity(left[i].text, n.text), i) for i in available),
                reverse=True,
            )
            if ranked and ranked[0][0] >= 0.76 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.08):
                score, i = ranked[0]
                available.remove(i)
                output.append(candidate(left[i], n, "文本一致" if score == 1 else "模糊匹配"))
            else:
                output.append(candidate(None, n, "待配对", has_counterpart=bool(left)))
        output.extend(candidate(left[i], None, "待配对", has_counterpart=bool(right)) for i in sorted(available))
    output.sort(key=lambda item: (list(GROUPS).index(item["group"]), (item["new"] or item["old"])["page"], [
        int(part) for part in re.findall(r"\d+", (item["new"] or item["old"])["number"])
    ]))
    for index, item in enumerate(output, 1):
        item["id"] = index
    return output
