"""Local task API and single-workstation review persistence."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pymupdf as fitz
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from openpyxl import load_workbook
from pydantic import BaseModel, Field
from pptx import Presentation

from .analysis import (
    AUTOMATIC_SCOPES, GROUPS, Clause, candidate, compare, declared_release, group_coverage, parse_document,
    source_checks, technical_files, text_diff,
)
from .exports import export
from .model import INCOMPLETE, enhance
from .interpretation import build_corpus, configuration, regenerate_overview, run_interpretation
from .review import ConclusionReview, QuestionUpdate, apply_review, apply_question, prepare_review_state
from .effective import effective_conclusion
from .reanalysis import ReanalysisStart, ReanalysisDecision, start_reanalysis, decide_reanalysis
from .reanalysis_service import run_reanalysis
from .interpretation_exports import PresentationRequest, export_presentation, TEMPLATE
from .corpus_evidence import prepare_corpus_evidence

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
DATA = Path(os.environ.get("REGULATION_DATA_DIR") or ROOT / "data").resolve()
SAMPLES = Path(os.environ.get("REGULATION_SAMPLE_DIR") or ROOT.parent / "Codex_法规AI交接包" / "测试法规" / "C-IASI").resolve()
SAMPLE_WORKBOOK = ROOT / "docs" / "工况一览表_格式联调样例.xlsx"
LIMIT = 60 * 1024 * 1024
STATUS = {"draft": "待分析", "running": "分析中", "ready": "待审核", "failed": "分析失败"}
KINDS = {"modified", "renumbered", "uncertain", "extracted", "unchanged", "added", "removed"}


@contextmanager
def connection():
    db = sqlite3.connect(DATA / "workbench.sqlite3", timeout=10)
    try:
        with db:
            yield db
    finally:
        db.close()


@contextmanager
def data_directory_lock():
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / ".server.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("数据目录已被另一个工作台占用。请关闭另一个实例，或指定独立的数据目录。") from exc
        yield


@asynccontextmanager
async def lifespan(_app):
    with data_directory_lock():
        with connection() as database:
            database.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            for task_id, raw in database.execute("SELECT id, payload FROM tasks").fetchall():
                task = json.loads(raw)
                if task["status"] == "running":
                    task.update(status="failed", progress="上次运行中断，可以重试")
                    database.execute("UPDATE tasks SET payload=? WHERE id=?", (json.dumps(task, ensure_ascii=False), task_id))
                if task.get("interpretation", {}).get("status") == "running":
                    task["interpretation"].update(status="failed", progress="上次 AI 解读中断，可以从成功批次继续")
                    save(database, task)
                if task.get("interpretation", {}).get("summary_refresh_status") == "running":
                    task["interpretation"].update(summary_refresh_status="outdated", summary_needs_refresh=True)
                    save(database, task)
                interrupted = False
                for job in task.get("interpretation", {}).get("reanalyses", []):
                    if job.get("status") == "running":
                        job.update(status="failed", progress="上次复核中断，原解读保留，可以重新复核",
                                   error="服务重启导致复核中断", completed_at=datetime.now(timezone.utc).isoformat())
                        interrupted = True
                if interrupted:
                    save(database, task)
        yield


app = FastAPI(title="法规研析工作台", lifespan=lifespan)


def read(db, task_id):
    row = db.execute("SELECT payload FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(404, "任务不存在")
    return json.loads(row[0])


def save(db, task):
    db.execute(
        "INSERT INTO tasks VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
        (task["id"], json.dumps(task, ensure_ascii=False)),
    )


def summary(task):
    public = {key: value for key, value in task.items()
              if key not in {"changes", "pair_history", "unpair_history", "next_change_id", "model_checkpoint", "interpretation"}}
    interpretation = task.get("interpretation", {})
    public["interpretation_status"] = interpretation.get("status", "not_started")
    reviewable = [row for row in interpretation.get("conclusions", []) if effective_conclusion(row).get("classification") != "editorial"]
    public["interpretation_total"] = len(reviewable)
    public["interpretation_approved"] = sum(row["status"] == "approved" for row in reviewable)
    public["counts"] = {kind: sum(c["kind"] == kind for c in task["changes"]) for kind in KINDS}
    public["coverage"] = {side: sorted(groups) for side, groups in group_coverage(task["changes"]).items()}
    public["approved"] = sum(c["status"] == "approved" for c in task["changes"])
    public["needs_edit"] = sum(c["status"] == "needs_edit" for c in task["changes"])
    public["pending_focus"] = public["needs_edit"] + sum(
        c["status"] == "pending" and (c["kind"] not in {"renumbered", "unchanged"} or bool(source_checks(c)))
        for c in task["changes"]
    )
    public["total"] = len(task["changes"])
    public["status_label"] = STATUS[task["status"]]
    return public


def doc_path(task, document):
    return DATA / task["id"] / (document["id"] + document["suffix"])


def find_document(task, doc_id):
    documents = task["documents"] + task.get("workbook_history", []) + task.get("template_history", [])
    doc = next((d for d in documents if d["id"] == doc_id), None)
    if not doc:
        raise HTTPException(404, "找不到该来源文件")
    return doc


def archive_upload(task, role, filename, stream):
    name = Path(filename.replace("\\", "/")).name
    suffix = {"old": ".pdf", "new": ".pdf", "reference_old": ".pdf", "reference_new": ".pdf", "workbook": ".xlsx", "template": ".pptx"}[role]
    if Path(name).suffix.lower() != suffix:
        raise ValueError(f"请为该资料选择 {suffix} 文件")
    document = {"id": uuid4().hex, "role": role, "name": name, "suffix": suffix}
    target = doc_path(task, document)
    digest = hashlib.sha256()
    size = 0
    try:
        with target.open("wb") as writer:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > LIMIT:
                    raise ValueError("单个文件须小于 60 MB")
                digest.update(chunk)
                writer.write(chunk)
        document["sha256"] = digest.hexdigest()
        if role == "workbook":
            workbook = load_workbook(target, read_only=True, data_only=True, keep_links=False)
            try:
                document["sheets"] = workbook.sheetnames
            finally:
                workbook.close()
        elif role == "template":
            deck = Presentation(target)
            if not deck.slide_layouts or not deck.slide_width or not deck.slide_height:
                raise ValueError("PPT 模板需要有效版式和页面尺寸。")
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return document


class TaskInput(BaseModel):
    title: str = Field(min_length=1, max_length=110)
    old_version: str = Field(default="2023 原版", max_length=48)
    new_version: str = Field(default="2026", min_length=1, max_length=48)
    scope: str = "mpdb"
    old_pages: str = ""
    new_pages: str = ""
    old_sections: str = Field(default="", max_length=200)
    new_sections: str = Field(default="", max_length=200)
    condition: str = Field(default="MPDB", min_length=1, max_length=48)


def create_task(config, inputs, background, *, sample_workbook=False):
    profile = AUTOMATIC_SCOPES.get(config.scope)
    if not profile and config.scope != "manual":
        raise HTTPException(422, "请选择被动安全对比范围")
    if config.scope == "manual" and any(not getattr(config, f"{role}_pages") for role, *_ in inputs if role in {"new", "old"}):
        raise HTTPException(422, "指定范围时，请为每份 PDF 填写物理页码区间")
    if config.scope == "manual" and any(sum(role == kind for role, *_ in inputs) > 1 for kind in ("old", "new")):
        raise HTTPException(422, "指定范围模式每侧接受一份 PDF")
    if any(word in config.condition for word in ("行人", "辅助驾驶", "车辆辅助", "主动安全")):
        raise HTTPException(422, "工况须属于车内乘员被动安全")
    task_id = uuid4().hex
    task = {
        **config.model_dump(), "id": task_id, "status": "draft", "progress": "资料已接收",
        "documents": [], "changes": [], "warnings": [], "analysis_mode": "本地规则",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if profile:
        task["condition"] = profile.condition
    if not any(role == "old" for role, *_ in inputs):
        task["old_version"] = ""
    folder = DATA / task_id
    folder.mkdir()
    try:
        for role, name, stream in inputs:
            doc = archive_upload(task, role, name, stream)
            if role == "workbook" and sample_workbook:
                doc["is_sample"] = True
            target = doc_path(task, doc)
            if doc["suffix"] == ".pdf":
                with fitz.open(target) as pdf:
                    if not pdf.is_pdf or pdf.needs_pass or not 1 <= len(pdf) <= 1000:
                        raise ValueError("请选择可读取且不超过 1000 页的 PDF")
                    doc["page_count"] = len(pdf)
                if config.scope == "manual":
                    parts = getattr(config, f"{role}_pages").split("-")
                    if len(parts) != 2 or not all(s.strip().isascii() and s.strip().isdigit() for s in parts):
                        raise ValueError("页码范围格式为 12-24")
                    first, last = map(int, parts)
                    if not 1 <= first <= last <= doc["page_count"]:
                        raise ValueError("页码范围不在 PDF 内")
                    doc["pages"] = [first, last]
                    roots = [part.strip().upper() for part in re.split(r"[,，、;；]", getattr(config, f"{role}_sections")) if part.strip()]
                    if any(not re.fullmatch(r"(?:[A-Z]\.)?\d+(?:\.\d+)*", root) for root in roots):
                        raise ValueError("条款范围请填写条款号，如 G.1 或 4.4.1；多个范围用逗号分隔")
                    if roots:
                        doc["section_roots"] = list(dict.fromkeys(roots))
            task["documents"].append(doc)
        with connection() as db:
            save(db, task)
    except Exception as exc:
        shutil.rmtree(folder)
        message = str(exc) if isinstance(exc, ValueError) and len(str(exc)) < 200 else "文件无法读取，请检查文件类型和完整性"
        raise HTTPException(422, message) from exc
    return start_analysis(task_id, background)


def start_analysis(task_id, background):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        if task["status"] not in {"draft", "failed"}:
            raise HTTPException(409, "分析已运行或完成")
        task.update(status="running", progress="恢复公司模型说明" if task.get("model_checkpoint") else "准备读取资料")
        save(db, task)
    background.add_task(analyze, task_id)
    return summary(task)


def local_candidates(task):
    clauses = {"new": [], "old": []}
    profile = AUTOMATIC_SCOPES.get(task["scope"])
    warnings = []
    declared = {side: declared_release(task[f"{side}_version"]) for side in clauses}
    revision_sources = set()
    for doc in task["documents"]:
        if doc["role"] not in clauses:
            continue
        with connection() as db:
            task["progress"] = f"读取 {doc['name']}"
            save(db, task)
        sections, blank = parse_document(doc, doc_path(task, doc), task["scope"])
        side = doc["role"]
        edition, revision = declared[side]
        if edition and doc.get("detected_version") and edition != doc["detected_version"]:
            raise ValueError(f"{doc['name']} 封面为 {doc['detected_version']} 版，与该侧填写的版本不一致。")
        if found := doc.get("detected_revision"):
            if revision != found:
                raise ValueError(
                    f"{doc['name']} 封面标注 {doc['detected_version']} 版 {found} 年修订，"
                    "请核对文件，或新建任务并注明修订年份。"
                )
            revision_sources.add(side)
        groups = {c.group for c in sections}
        if profile:
            duplicate = groups & {c.group for c in clauses[side]}
            if duplicate:
                names = "、".join(GROUPS[g] for g in sorted(duplicate))
                raise ValueError(f"同一版本上传了多份{names}，请在原版和修订版中选择一份。")
        doc["parsed_groups"] = sorted(groups)
        clauses[side].extend(sections)
        if blank:
            warnings.append(f"{doc['name']} 存在无文本页 {', '.join(map(str, blank))}，请查阅原 PDF。")
    for side, (_, revision) in declared.items():
        if revision and side not in revision_sources:
            label = "旧版" if side == "old" else "新版"
            raise ValueError(f"{label}声明为 {revision} 年修订，上传文件封面未找到该修订年份，请核对资料。")
    if profile:
        expected = {profile.rating_group, *profile.appendices.values()}
        for side, records in clauses.items():
            if not records:
                continue
            groups = {c.group for c in records}
            missing = [GROUPS[key] for key in GROUPS if key in expected and key not in groups]
            if missing:
                warnings.append(f"{task[f'{side}_version']} 资料未覆盖：{'、'.join(missing)}。")
        warnings.append("外部技术文件、图形和表格中的公式以原 PDF 与引用附件为准。")
    with connection() as db:
        task["progress"] = "对齐试验及评价条款"
        save(db, task)
    return compare(clauses["old"], clauses["new"]), warnings


def analyze(task_id):
    with connection() as db:
        task = read(db, task_id)
    try:
        if "model_checkpoint" not in task:
            items, warnings = local_candidates(task)
            task.update(changes=items, warnings=warnings, model_checkpoint={"processed": [], "incomplete": False})
        state = task["model_checkpoint"]
        task["progress"] = "生成可选的公司模型说明"
        with connection() as db:
            save(db, task)

        def checkpoint(ids, incomplete):
            state["processed"].extend(ids)
            state["incomplete"] |= incomplete
            task["progress"] = f"公司模型已处理 {len(state['processed'])} 条候选"
            with connection() as db:
                save(db, task)

        model_warning = enhance(task["changes"], set(state["processed"]), checkpoint)
        model_count = sum(bool(item.get("model_note")) for item in task["changes"])
        if model_warning or state["incomplete"]:
            task["warnings"].append(INCOMPLETE)
        task.pop("model_checkpoint")
        task.update(
            status="ready", progress="已生成候选条目",
            analysis_mode=f"本地规则 + 公司模型（{model_count} 条说明）" if model_count else "本地规则",
        )
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) else "处理失败，请核对资料范围后重试"
        task.update(status="failed", progress=message)
    with connection() as db:
        save(db, task)


@app.get("/api/tasks")
def list_tasks():
    with connection() as db:
        rows = db.execute("SELECT payload FROM tasks ORDER BY rowid DESC").fetchall()
    return [summary(json.loads(row[0])) for row in rows]


@app.post("/api/tasks", status_code=201)
def upload_task(
    background: BackgroundTasks, metadata: str = Form(...), new_pdf: list[UploadFile] = File(...),
    old_pdf: list[UploadFile] = File(default=[]), workbook: UploadFile | None = File(None),
    template: UploadFile | None = File(None),
):
    try:
        config = TaskInput.model_validate_json(metadata)
    except ValueError as exc:
        raise HTTPException(422, "任务名称、版本或范围信息无效") from exc
    if len(new_pdf) + len(old_pdf) > 10:
        raise HTTPException(422, "每个任务最多上传 10 份 PDF")
    inputs = [(side, f.filename or "", f.file) for side, files in (("old", old_pdf), ("new", new_pdf)) for f in files]
    if workbook:
        inputs.append(("workbook", workbook.filename or "", workbook.file))
    if template:
        inputs.append(("template", template.filename or "", template.file))
    return create_task(config, inputs, background)


def sample_files():
    old = SAMPLES / "2023"
    new = SAMPLES / "2026" / "车内乘员安全"
    return [
        ("old", old / "车内乘员安全指数-正面50%偏置碰撞试验规程（2023版）.pdf"),
        ("old", old / "车内乘员安全指数-正面50%偏置碰撞评价规程（2023版）.pdf"),
        ("old", old / "车内乘员安全指数-乘员膝部保护动态试验规程（2023版）.pdf"),
        ("new", new / "车内乘员安全指数测试评价规程（2026版）.pdf"),
    ]


@app.get("/api/sample")
def sample_info():
    with connection() as db:
        tasks = [json.loads(row[0]) for row in db.execute("SELECT payload FROM tasks ORDER BY rowid DESC").fetchall()]
    pilot = next((task["id"] for task in tasks if task.get("is_pilot") and task.get("interpretation", {}).get("status") == "ready"), None)
    return {"available": bool(pilot) or all(path.is_file() for _, path in sample_files()),
            "workbook_available": SAMPLE_WORKBOOK.is_file(), "pilot_task_id": pilot}


@app.post("/api/sample", status_code=201)
def sample(background: BackgroundTasks, with_workbook: bool = False, with_references: bool = False):
    from contextlib import ExitStack

    files = sample_files()
    if not all(path.is_file() for _, path in files):
        raise HTTPException(404, "当前工作目录未发现完整试点资料")
    if with_workbook:
        if not SAMPLE_WORKBOOK.is_file():
            raise HTTPException(404, "当前工作目录未发现工况表联调样例")
        files.append(("workbook", SAMPLE_WORKBOOK))
    if with_references:
        reference = SAMPLES / "2023" / "车内乘员安全指数-前排假人及座椅调节规程（2023版）.pdf"
        if reference.is_file():
            files.append(("reference_old", reference))
    with ExitStack() as stack:
        return create_task(
            TaskInput(title="C-IASI 正面 50% 偏置碰撞"),
            [(side, path.name, stack.enter_context(path.open("rb"))) for side, path in files],
            background,
            sample_workbook=with_workbook,
        )


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str):
    with connection() as db:
        return summary(read(db, task_id))


@app.post("/api/tasks/{task_id}/analyze", status_code=202)
def retry(task_id: str, background: BackgroundTasks):
    return start_analysis(task_id, background)


def change_view(item):
    return {**item, "technical_files": technical_files(item), "source_checks": source_checks(item)}


@app.get("/api/tasks/{task_id}/changes")
def changes(task_id: str):
    with connection() as db:
        task = read(db, task_id)
    return [change_view(item) for item in task["changes"]] if task["status"] == "ready" else []


@app.get("/api/tasks/{task_id}/changes/{item_id}/text-diff")
def preview_text_diff(task_id: str, item_id: int, revision: int):
    with connection() as db:
        task = read(db, task_id)
    if task["status"] != "ready":
        raise HTTPException(409, "请先完成分析")
    item = next((change for change in task["changes"] if change["id"] == item_id), None)
    if not item:
        raise HTTPException(404, "候选条目不存在")
    if item["revision"] != revision:
        raise HTTPException(409, "条目已更新，请刷新后查看")
    return text_diff((item["old"] or {}).get("text"), (item["new"] or {}).get("text"))


class FieldUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    old: str = Field(max_length=100)
    new: str = Field(max_length=100)
    unit: str = Field(max_length=30)
    old_tolerance: str = Field(max_length=100)
    new_tolerance: str = Field(max_length=100)
    condition: str = Field(max_length=250)


class Review(BaseModel):
    status: str
    kind: str
    topic: str = Field(min_length=1, max_length=120)
    reviewed_explanation: str | None = Field(default=None, max_length=500)
    review_note: str = Field(max_length=5000)
    fields: list[FieldUpdate] = Field(max_length=30)
    revision: int


class PairRequest(BaseModel):
    counterpart_id: int = Field(gt=0)
    revision: int = Field(ge=0)
    counterpart_revision: int = Field(ge=0)


class UnpairRequest(BaseModel):
    revision: int = Field(ge=0)


@app.post("/api/tasks/{task_id}/changes/{item_id}/pair")
def pair(task_id: str, item_id: int, request: PairRequest):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        if task["status"] != "ready":
            raise HTTPException(409, "请先完成分析")
        items = {entry["id"]: entry for entry in task["changes"]}
        item, other = items.get(item_id), items.get(request.counterpart_id)
        if not item or not other or item is other:
            raise HTTPException(409, "条目已配对或不在该任务中，请刷新列表")
        if item["revision"] != request.revision or other["revision"] != request.counterpart_revision:
            raise HTTPException(409, "条目已更新，请刷新后重试")
        if (item["group"] != other["group"]
                or any(entry["kind"] != "uncertain" or entry["status"] == "approved" for entry in (item, other))
                or bool(item["old"]) == bool(item["new"])
                or bool(other["old"]) == bool(other["new"])
                or bool(item["old"]) == bool(other["old"])):
            raise HTTPException(422, "请选择同一规程分组、证据版本相反的两条待核验记录")

        old = Clause(**(item["old"] or other["old"]))
        new = Clause(**(item["new"] or other["new"]))
        merged = candidate(old, new, "人工配对")
        # Pairing establishes correspondence. Approval remains a separate action.
        merged.update(id=item_id, revision=item["revision"] + 1, topic=item["topic"])
        notes = [entry["review_note"] for entry in (item, other) if entry["review_note"].strip()]
        merged["review_note"] = "\n".join(dict.fromkeys(notes))[:5000]
        task.setdefault("pair_history", []).append({
            "at": datetime.now(timezone.utc).isoformat(),
            "result_id": item_id,
            "old": item if item["old"] else other,
            "new": item if item["new"] else other,
        })
        task["changes"] = [
            merged if entry["id"] == item_id else entry
            for entry in task["changes"] if entry["id"] != other["id"]
        ]
        save(db, task)
        return change_view(merged)


@app.post("/api/tasks/{task_id}/changes/{item_id}/unpair")
def unpair(task_id: str, item_id: int, request: UnpairRequest):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        if task["status"] != "ready":
            raise HTTPException(409, "请先完成分析")
        items = task["changes"]
        item = next((entry for entry in items if entry["id"] == item_id), None)
        if not item or item["revision"] != request.revision:
            raise HTTPException(409, "条目已更新，请刷新后重试")
        if not (item["old"] and item["new"]):
            raise HTTPException(422, "当前条目只有一侧证据")

        next_id = task.get("next_change_id")
        if next_id is None:
            # Tasks created before unpair can already have IDs consumed by pairing.
            used = [entry["id"] for entry in items]
            for entry in task.get("pair_history", []):
                used.extend((entry["old"]["id"], entry["new"]["id"]))
            next_id = max(used) + 1
        task["next_change_id"] = next_id + 1
        old = candidate(Clause(**item["old"]), None, "人工解除配对")
        new = candidate(None, Clause(**item["new"]), "人工解除配对")
        old["id"] = next_id
        new.update(id=item_id, revision=item["revision"] + 1)
        task.setdefault("unpair_history", []).append({
            "at": datetime.now(timezone.utc).isoformat(),
            "original": item,
            "old_id": old["id"],
            "new_id": new["id"],
        })
        task["changes"] = [new if entry["id"] == item_id else entry for entry in items] + [old]
        save(db, task)
        return {"old": change_view(old), "new": change_view(new)}


@app.patch("/api/tasks/{task_id}/changes/{item_id}")
def review(task_id: str, item_id: int, update: Review):
    if update.status not in {"pending", "approved", "needs_edit"} or update.kind not in KINDS:
        raise HTTPException(422, "审核状态或差异类型无效")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        if task["status"] != "ready":
            raise HTTPException(409, "请先完成分析")
        item = next((c for c in task["changes"] if c["id"] == item_id), None)
        if not item:
            raise HTTPException(404, "候选条目不存在")
        if item["revision"] != update.revision:
            raise HTTPException(409, "此条记录已更新，请刷新后重试")
        if update.status == "approved" and update.kind == "uncertain":
            raise HTTPException(422, "请先确认差异类型，或将其标记为需核验")
        if update.status == "approved":
            if update.kind in {"modified", "renumbered", "unchanged"} and not (item["old"] and item["new"]):
                raise HTTPException(422, "确认修改或编号调整需要新旧两侧证据")
            if update.kind in {"added", "extracted"} and (not item["new"] or item["old"]):
                raise HTTPException(422, "新增或新版摘录需要新版原文且无旧版对应")
            if update.kind == "removed" and (not item["old"] or item["new"]):
                raise HTTPException(422, "确认删除需要旧版原文且无新版对应")
            if update.kind in {"added", "removed"}:
                opposite = "old" if update.kind == "added" else "new"
                if item["group"] not in group_coverage(task["changes"])[opposite]:
                    if update.kind == "added":
                        raise HTTPException(422, "本分组缺少旧版规程。可先按新版摘录确认，补齐后再判断新增。")
                    raise HTTPException(422, "本分组缺少新版规程。补齐资料后再判断删除。")
        item.update(update.model_dump(exclude={"revision"}, exclude_unset=True), revision=update.revision + 1)
        save(db, task)
        return change_view(item)


@app.get("/api/tasks/{task_id}/documents/{doc_id}")
def original(task_id: str, doc_id: str):
    with connection() as db:
        task = read(db, task_id)
    doc = find_document(task, doc_id)
    return FileResponse(doc_path(task, doc), filename=doc["name"], content_disposition_type="inline")


@app.put("/api/tasks/{task_id}/workbook")
def attach_workbook(task_id: str, workbook: UploadFile = File(...), previous_id: str = Form("")):
    return replace_attachment(task_id, "workbook", workbook, previous_id)


@app.put("/api/tasks/{task_id}/template")
def attach_template(task_id: str, template: UploadFile = File(...), previous_id: str = Form("")):
    return replace_attachment(task_id, "template", template, previous_id)


def replace_attachment(task_id, role, upload, previous_id):
    label, extension = ("工况表", "XLSX") if role == "workbook" else ("送审模板", "PPTX")
    with connection() as db:
        task = read(db, task_id)
    if task["status"] != "ready":
        raise HTTPException(409, f"请在分析完成后补充{label}")
    try:
        document = archive_upload(task, role, upload.filename or "", upload.file)
    except Exception as exc:
        message = str(exc) if isinstance(exc, ValueError) and len(str(exc)) < 200 else f"无法读取{label}，请检查 {extension} 文件。"
        raise HTTPException(422, message) from exc

    attached = False
    try:
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            task = read(db, task_id)
            if task["status"] != "ready":
                raise HTTPException(409, f"请在分析完成后补充{label}")
            current = next((doc for doc in task["documents"] if doc["role"] == role), None)
            if current and current["sha256"] == document["sha256"] and current["name"] == document["name"]:
                return summary(task)
            if previous_id != (current["id"] if current else ""):
                raise HTTPException(409, f"当前{label}已变更，请刷新后再更换。")
            if current:
                task.setdefault(f"{role}_history", []).append(current)
                task["documents"].remove(current)
            task["documents"].append(document)
            save(db, task)
        attached = True
        return summary(task)
    finally:
        if not attached:
            doc_path(task, document).unlink(missing_ok=True)


@app.get("/api/tasks/{task_id}/documents/{doc_id}/pages/{page}")
def page_image(task_id: str, doc_id: str, page: int):
    with connection() as db:
        task = read(db, task_id)
    doc = find_document(task, doc_id)
    if not 1 <= page <= doc.get("page_count", 0):
        raise HTTPException(404, "该 PDF 页码不存在")
    with fitz.open(doc_path(task, doc)) as pdf:
        png = pdf[page - 1].get_pixmap(matrix=fitz.Matrix(1.25, 1.25), alpha=False).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/tasks/{task_id}/exports/{kind}")
def generate(task_id: str, kind: str):
    with connection() as db:
        task = read(db, task_id)
    if task["status"] != "ready":
        raise HTTPException(409, "请先完成分析")
    if kind not in {"diff", "conditions", "brief"}:
        raise HTTPException(404, "成果类型不存在")
    paths = {doc["role"]: doc_path(task, doc) for doc in task["documents"]}
    try:
        content, name, mime = export(task, kind, paths)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    from urllib.parse import quote

    return Response(content, media_type=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


def interpretation_job(task_id, run_id):
    def checkpoint(state):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = read(db, task_id)
            result = current.get("interpretation", {})
            if result.get("run_id") != run_id:
                raise ValueError("AI 解读运行已被替换")
            result.update(checkpoint=state, progress=state["progress"])
            save(db, current)

    with connection() as db:
        task = read(db, task_id)
    state = task["interpretation"]
    try:
        paths = {doc["id"]: doc_path(task, doc) for doc in task["documents"] if doc["suffix"] == ".pdf"}
        corpus = build_corpus(task, paths)
        with connection() as db:
            current = read(db, task_id)
            if current.get("interpretation", {}).get("run_id") == run_id:
                current["interpretation"]["progress"] = "正在核对原页表格、图形与公式，并准备关联条款"
                save(db, current)
        corpus = prepare_corpus_evidence(corpus, task["documents"], paths, DATA / task_id / "inspection-cache")
        result = run_interpretation(corpus, checkpoint, state.get("checkpoint"))
        result["evidence_inspection"] = corpus["metadata"].get("evidence_inspection", {})
        result["evidence_inspection_usage"] = corpus.get("inspection_usage", [])
        result.update(status="ready", progress="AI 分层解读已生成", run_id=run_id,
                      started_at=state["started_at"], completed_at=datetime.now(timezone.utc).isoformat(),
                      metrics={"review_actions": 0, "interaction_actions": 0, "changed_characters": 0, "events": []})
    except Exception as exc:
        result = {**state, "status": "failed", "error_type": type(exc).__name__,
                  "progress": str(exc) if isinstance(exc, ValueError) else "AI 解读连接中断，可从成功批次重试"}
        with connection() as db:
            latest = read(db, task_id).get("interpretation", {})
        if latest.get("checkpoint"):
            result["checkpoint"] = latest["checkpoint"]
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        current = read(db, task_id)
        if current.get("interpretation", {}).get("run_id") == run_id:
            current["interpretation"] = result
            save(db, current)


@app.get("/api/interpretation/config")
def interpretation_config():
    _, model, key = configuration()
    return {"configured": bool(key), "model": model}


class InterpretationStart(BaseModel):
    restart: bool = False
    discard_review: bool = False


@app.post("/api/tasks/{task_id}/interpretation", status_code=202)
def start_interpretation(task_id: str, request: InterpretationStart, background: BackgroundTasks):
    if not configuration()[2]:
        raise HTTPException(422, "请在项目 .env 配置 AIHUBMIX_API_KEY")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        if task["status"] != "ready":
            raise HTTPException(409, "请先完成资料解析")
        previous = task.get("interpretation", {})
        if previous.get("status") == "running":
            raise HTTPException(409, "AI 解读正在进行")
        if any(job.get("status") == "running" for job in previous.get("reanalyses", [])):
            raise HTTPException(409, "事项复核正在运行，完成后再重新分析")
        if previous.get("status") == "ready" and not request.restart:
            return {"status": "ready", "run_id": previous["run_id"]}
        if request.restart and previous.get("metrics", {}).get("review_actions") and not request.discard_review:
            raise HTTPException(409, "重新分析会替换本次 AI 审核记录，请明确确认后重试")
        run_id = uuid4().hex
        task["interpretation"] = {"run_id": run_id, "status": "running", "progress": "准备原文与引用上下文",
                                  "started_at": datetime.now(timezone.utc).isoformat(),
                                  "checkpoint": previous.get("checkpoint")}
        save(db, task)
    background.add_task(interpretation_job, task_id, run_id)
    return {"status": "running", "run_id": run_id}


@app.get("/api/tasks/{task_id}/interpretation")
def get_interpretation(task_id: str):
    with connection() as db:
        result = read(db, task_id).get("interpretation", {"status": "not_started"})
    prepare_review_state(result)
    return {key: value for key, value in result.items() if key not in {"checkpoint", "review_receipts"}}


@app.get("/api/tasks/{task_id}/trace")
def task_trace(task_id: str):
    with connection() as db:
        task = read(db, task_id)
    return {key: task.get(key, []) for key in ("pair_history", "unpair_history")}


def overview_revision(result):
    return [(item["id"], item["revision"]) for item in result["conclusions"]]


def overview_job(task_id, run_id, snapshot, refresh_id):
    with connection() as db:
        initial = read(db, task_id)["interpretation"]
    try:
        updated, usage = regenerate_overview(initial)
        error = ""
    except Exception as exc:
        updated, usage = {}, getattr(exc, "model_usage", [])
        error = "概览更新未完成，已保存的审核结论继续保留。" + (str(exc)[:1200] if isinstance(exc, ValueError) else "连接中断，可重试。")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        result = task.get("interpretation", {})
        if result.get("run_id") != run_id or result.get("summary_refresh_id") != refresh_id:
            return
        result.setdefault("usage", []).extend(usage)
        if overview_revision(result) != snapshot:
            result.update(summary_refresh_status="outdated", summary_needs_refresh=True)
        elif error:
            result.update(summary_refresh_status="failed", summary_needs_refresh=True, summary_refresh_error=error)
        else:
            result.update(updated, summary_refresh_status="ready", summary_needs_refresh=False)
            result.pop("summary_refresh_error", None)
        save(db, task)


@app.post("/api/tasks/{task_id}/interpretation/overview", status_code=202)
def update_overview(task_id: str, background: BackgroundTasks):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        result = task.get("interpretation", {})
        if result.get("status") != "ready":
            raise HTTPException(409, "请先完成 AI 解读")
        if result.get("summary_refresh_status") == "running":
            raise HTTPException(409, "概览正在更新")
        refresh_id = uuid4().hex
        result.update(summary_refresh_status="running", summary_refresh_id=refresh_id)
        snapshot = overview_revision(result)
        run_id = result["run_id"]
        save(db, task)
    background.add_task(overview_job, task_id, run_id, snapshot, refresh_id)
    return {"status": "running"}


class InterpretationEvent(BaseModel):
    run_id: str
    action: str
    target: str = Field(default="", max_length=100)


@app.post("/api/tasks/{task_id}/interpretation/events")
def interpretation_event(task_id: str, update: InterpretationEvent):
    if update.action not in {"overview_open", "topic_open", "detail_open", "edit_open", "evidence_open"}:
        raise HTTPException(422, "交互动作无效")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        result = task.get("interpretation", {})
        if result.get("status") != "ready" or result.get("run_id") != update.run_id:
            raise HTTPException(409, "解读版本已变化，请刷新")
        metrics = result["metrics"]
        now = datetime.now(timezone.utc).isoformat()
        metrics.setdefault("review_started_at", now)
        metrics["last_action_at"] = now
        metrics["interaction_actions"] = metrics.get("interaction_actions", 0) + 1
        metrics["events"].append({"at": now, "action": update.action, "target": update.target})
        save(db, task)
    return metrics


@app.patch("/api/tasks/{task_id}/interpretation/conclusions/{conclusion_id}")
def review_conclusion(task_id: str, conclusion_id: str, update: ConclusionReview):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        item, changed = apply_review(task.get("interpretation", {}), conclusion_id, update)
        if changed:
            save(db, task)
    return review_response(task["interpretation"], item)


@app.post("/api/tasks/{task_id}/interpretation/conclusions/{conclusion_id}/question")
def review_question(task_id: str, conclusion_id: str, update: QuestionUpdate):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        item, changed = apply_question(task.get("interpretation", {}), conclusion_id, update)
        if changed:
            save(db, task)
    return review_response(task["interpretation"], item)


def review_response(result, item):
    # One committed response drives the item, question list and progress together.
    return {**item, "review_state": {key: result.get(key) for key in
        ("questions", "review_history", "metrics", "summary_needs_refresh", "reanalyses", "sources")}}


def reanalysis_job(task_id, run_id, job_id):
    def persist_progress(message):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = read(db, task_id)
            state = current.get("interpretation", {})
            if state.get("run_id") != run_id:
                return
            saved = next((row for row in state.get("reanalyses", []) if row["id"] == job_id), None)
            if saved and saved["status"] == "running":
                saved["progress"] = message
                save(db, current)

    with connection() as db:
        task = read(db, task_id)
    state = task.get("interpretation", {})
    job = next((row for row in state.get("reanalyses", []) if row["id"] == job_id), None)
    if state.get("run_id") != run_id or not job or job["status"] != "running":
        return
    try:
        paths = {doc["id"]: doc_path(task, doc) for doc in task["documents"] if doc["suffix"] == ".pdf"}
        output = run_reanalysis(task, job, paths, persist_progress)
        output.update(status="ready", progress="复核建议已生成，等待工程师决定是否采纳")
    except Exception as exc:
        output = {"status": "failed", "progress": "复核未完成，原解读及疑问已保留，可以重试",
                  "error": str(exc)[:1800] if isinstance(exc, ValueError) else "原页读取或模型连接异常，可重试",
                  "usage": getattr(exc, "model_usage", [])}
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        current = read(db, task_id)
        state = current.get("interpretation", {})
        saved = next((row for row in state.get("reanalyses", []) if row["id"] == job_id), None)
        if state.get("run_id") == run_id and saved and saved["status"] == "running":
            saved.update(output, completed_at=datetime.now(timezone.utc).isoformat())
            state.setdefault("usage", []).extend(output.get("usage", []))
            save(db, current)


@app.post("/api/tasks/{task_id}/interpretation/conclusions/{conclusion_id}/reanalyses", status_code=202)
def create_reanalysis(task_id: str, conclusion_id: str, update: ReanalysisStart, background: BackgroundTasks):
    if not configuration()[2]:
        raise HTTPException(422, "请先在项目 .env 配置模型接口")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        job, created = start_reanalysis(task.get("interpretation", {}), conclusion_id, update)
        if created:
            save(db, task)
    if created:
        background.add_task(reanalysis_job, task_id, update.run_id, job["id"])
    return job


@app.get("/api/tasks/{task_id}/interpretation/conclusions/{conclusion_id}/reanalyses")
def list_reanalyses(task_id: str, conclusion_id: str):
    with connection() as db:
        state = read(db, task_id).get("interpretation", {})
    return [job for job in state.get("reanalyses", []) if job["conclusion_id"] == conclusion_id]


@app.post("/api/tasks/{task_id}/interpretation/conclusions/{conclusion_id}/reanalyses/{job_id}/decision")
def review_reanalysis(task_id: str, conclusion_id: str, job_id: str, update: ReanalysisDecision):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        task = read(db, task_id)
        item, job, changed = decide_reanalysis(task.get("interpretation", {}), conclusion_id, job_id, update)
        if changed:
            save(db, task)
    return review_response(task["interpretation"], item)


@app.get("/api/interpretation/presentation-template")
def download_presentation_template():
    if not TEMPLATE.is_file():
        raise HTTPException(503, "送审模板尚未部署，请联系维护人员")
    return FileResponse(TEMPLATE, media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                        filename="法规研析_可复用送审模板_v2.pptx")


@app.post("/api/tasks/{task_id}/interpretation/presentation")
def download_interpretation_presentation(task_id: str, request: PresentationRequest):
    with connection() as db:
        task = read(db, task_id)
    paths = {document["id"]: doc_path(task, document) for document in task["documents"] if document["suffix"] == ".pdf"}
    output, snapshot = export_presentation(task, request, DATA / task_id / "interpretation-exports", paths)
    return FileResponse(output, media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        filename="法规解读_" + ("已确认项" if request.scope == "confirmed" else "送审草稿") + ".pptx",
        headers={"X-Interpretation-Snapshot": snapshot["digest"]})


FRONTEND = Path(os.environ.get("REGULATION_FRONTEND_DIR") or ROOT / "frontend" / "dist").resolve()
if FRONTEND.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="workbench")
