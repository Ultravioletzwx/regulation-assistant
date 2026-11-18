"""Persistent review transitions. Called inside the task's SQLite transaction."""
import hashlib
import json
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class ReviewVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    revision: int = Field(ge=0)
    request_id: str | None = Field(default=None, min_length=1, max_length=100)


class ConclusionReview(ReviewVersion):
    status: Literal["approved", "needs_edit", "pending"]
    summary: str | None = Field(default=None, min_length=1, max_length=2400)
    review_note: str | None = Field(default=None, max_length=1800)
    resolve_question: bool = False


class QuestionUpdate(ReviewVersion):
    action: Literal["upsert", "close"] = "upsert"
    reason: Literal["interpretation", "numeric", "pairing", "evidence", "other"] | None = None
    note: str = Field(default="", max_length=1800)
    question_id: str | None = None
    question_revision: int | None = Field(default=None, ge=0)


def prepare_review_state(result):
    """Derive legacy metadata without changing past statuses, revisions or metrics."""
    if result.get("status") != "ready":
        return result
    events = result.setdefault("metrics", {}).setdefault("events", [])
    if "review_history" not in result:
        result["review_history"] = [
            {"id": f"legacy-event-{i}", "conclusion_id": e["conclusion"], "at": e.get("at"),
             "action": "legacy_" + e.get("status", "pending"), "status": e.get("status"),
             "changed_characters": e.get("changed_characters", 0), "legacy": True}
            for i, e in enumerate(events) if "conclusion" in e]
    if "questions" not in result:
        result["questions"] = []
        for item in result.get("conclusions", []):
            if item["status"] != "needs_edit":
                continue
            last = next((e for e in reversed(events) if e.get("conclusion") == item["id"] and e.get("status") == "needs_edit"), {})
            result["questions"].append({"id": "legacy-" + item["id"], "conclusion_id": item["id"],
                "reason": "legacy", "note": item.get("review_note", ""), "status": "open", "revision": 0,
                "created_at": last.get("at"), "updated_at": last.get("at"), "closed_at": None, "legacy": True})
    for item in result.get("conclusions", []):
        last = next((e for e in reversed(events) if e.get("conclusion") == item["id"]), {})
        item.setdefault("last_saved_at", last.get("at"))
        last_approval = next((e for e in reversed(events) if e.get("conclusion") == item["id"] and e.get("status") == "approved"), {})
        item.setdefault("reviewed_at", last_approval.get("at"))
    result.setdefault("review_receipts", {})
    return result


def begin(result, conclusion_id, update, operation):
    if result.get("status") != "ready" or result.get("run_id") != update.run_id:
        raise HTTPException(409, "解读版本已变化，请重新加载；本地草稿可继续保留")
    prepare_review_state(result)
    item = next((row for row in result["conclusions"] if row["id"] == conclusion_id), None)
    if not item:
        raise HTTPException(404, "找不到该解读事项")
    signature = hashlib.sha256(json.dumps({"target": conclusion_id, "operation": operation,
        "update": update.model_dump()}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    receipt = result["review_receipts"].get(update.request_id) if update.request_id else None
    if receipt:
        if receipt["signature"] != signature:
            raise HTTPException(409, "该请求编号已经用于另一项操作，请重新提交")
        return item, signature, True
    if item["revision"] != update.revision:
        raise HTTPException(409, "此结论已更新，请重新加载后核对；本地草稿可继续保留")
    return item, signature, False


def receipt(result, update, signature, item):
    if update.request_id:
        result["review_receipts"][update.request_id] = {"signature": signature, "conclusion_id": item["id"],
                                                     "revision": item["revision"]}


def changed_characters(before, after):
    return sum(max(j - i, l - k) for tag, i, j, k, l in SequenceMatcher(None, before, after, autojunk=False).get_opcodes() if tag != "equal")


def record(result, item, action, before, changed=0, question=None):
    now = datetime.now(timezone.utc).isoformat()
    item["revision"] += 1
    item["last_saved_at"] = now
    if item["status"] == "approved":
        item["reviewed_at"] = now
    history = {"id": uuid4().hex, "conclusion_id": item["id"], "at": now, "action": action,
               "before": before, "status": item["status"], "revision": item["revision"],
               "summary": item.get("reviewed_summary", item["summary"]), "review_note": item.get("review_note", ""),
               "changed_characters": changed, "question_id": question.get("id") if question else None}
    if question:
        history["question"] = {key: question.get(key) for key in ("reason", "note", "status", "revision")}
    result["review_history"].append(history)
    metrics = result["metrics"]
    metrics.setdefault("review_started_at", now)
    metrics["last_action_at"] = now
    metrics["review_actions"] = metrics.get("review_actions", 0) + 1
    metrics["changed_characters"] = metrics.get("changed_characters", 0) + changed
    metrics["events"].append({"at": now, "conclusion": item["id"], "status": item["status"],
                              "action": action, "changed_characters": changed})
    return now


def apply_review(result, conclusion_id, update):
    item, signature, replay = begin(result, conclusion_id, update, "review")
    if replay:
        return item, False
    open_questions = [q for q in result["questions"] if q["conclusion_id"] == conclusion_id and q["status"] == "open"]
    if open_questions and update.status in {"approved", "pending"} and not update.resolve_question:
        raise HTTPException(409, "此事项仍有未处理疑问，请处理后确认，或明确选择确认并关闭疑问")
    before_summary = item.get("reviewed_summary", item["summary"])
    after_summary = update.summary.strip() if update.summary is not None else before_summary
    if not after_summary:
        raise HTTPException(422, "解读结论不能为空")
    before_note = item.get("review_note", "")
    after_note = update.review_note if update.review_note is not None else before_note
    changed = changed_characters(before_summary, after_summary) + changed_characters(before_note, after_note)
    if item["status"] == update.status and not changed and not (open_questions and update.resolve_question):
        receipt(result, update, signature, item)
        return item, bool(update.request_id)
    before = {"status": item["status"], "summary": before_summary, "review_note": before_note}
    item["status"] = update.status
    if update.summary is not None:
        item["reviewed_summary"] = after_summary
    if update.review_note is not None:
        item["review_note"] = after_note
    if changed:
        result["summary_needs_refresh"] = True
    action = "edited_and_approved" if changed and update.status == "approved" else "edited" if changed else "approved" if update.status == "approved" else "reopened" if update.status == "pending" else "question_marked"
    now = record(result, item, action, before, changed)
    if update.resolve_question:
        for question in open_questions:
            question.update(status="closed", closed_at=now, updated_at=now, revision=question["revision"] + 1)
        result["review_history"][-1]["closed_questions"] = [q["id"] for q in open_questions]
    if update.status == "needs_edit" and not open_questions:
        result["questions"].append({"id": uuid4().hex, "conclusion_id": conclusion_id,
            "reason": "legacy", "note": after_note, "status": "open", "revision": 0,
            "created_at": now, "updated_at": now, "closed_at": None, "legacy": True})
    receipt(result, update, signature, item)
    return item, True


def apply_question(result, conclusion_id, update):
    item, signature, replay = begin(result, conclusion_id, update, "question")
    if replay:
        return item, False
    question = next((q for q in result["questions"] if q["conclusion_id"] == conclusion_id and
                     (q["id"] == update.question_id if update.question_id else q["status"] == "open")), None)
    if update.question_id and not question:
        raise HTTPException(404, "找不到该疑问")
    if question and update.question_revision is not None and question["revision"] != update.question_revision:
        raise HTTPException(409, "此疑问已经更新，请重新加载后核对")
    before = {"status": item["status"], "summary": item.get("reviewed_summary", item["summary"])}
    if update.action == "close":
        if not question or question["status"] != "open":
            raise HTTPException(409, "该疑问已关闭或不存在，请重新加载")
        question["status"] = "closed"
        question["revision"] += 1
        item["status"] = "pending"
        now = record(result, item, "question_closed", before, question=question)
        question.update(updated_at=now, closed_at=now)
    else:
        if not update.reason or (update.reason == "other" and not update.note.strip()):
            raise HTTPException(422, "请选择疑问原因；其他问题需用一句话描述")
        if question and question["status"] == "closed":
            raise HTTPException(409, "该疑问已经关闭，请重新提出疑问")
        note = update.note.strip()
        if question and question["reason"] == update.reason and question["note"] == note:
            receipt(result, update, signature, item)
            return item, bool(update.request_id)
        changed = changed_characters(question.get("note", "") if question else "", note)
        action = "question_updated" if question else "question_created"
        if not question:
            question = {"id": uuid4().hex, "conclusion_id": conclusion_id, "revision": -1, "created_at": None}
            result["questions"].append(question)
        question.update(reason=update.reason, note=note, status="open", revision=question["revision"] + 1, legacy=False, closed_at=None)
        item["status"] = "needs_edit"
        now = record(result, item, action, before, changed, question)
        question["updated_at"] = now
        if action == "question_created":
            question["created_at"] = now
    receipt(result, update, signature, item)
    return item, True
