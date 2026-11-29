"""Evidence-checked proposals and non-destructive engineer decisions."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import re
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field

from .analysis import compact
from .effective import effective_conclusion
from .interpretation import Evidence, ModelData, numeric_tokens
from .review import ReviewVersion, begin, receipt, record


class ReanalysisStart(ReviewVersion):
    question_id: str
    question_revision: int = Field(ge=0)


class ReanalysisDecision(ReviewVersion):
    action: Literal["adopt", "retain"]


class ProposalFinding(ModelData):
    title: str = Field(min_length=1, max_length=140)
    old_requirement: str = Field(max_length=1800)
    new_requirement: str = Field(max_length=1800)
    explanation: str = Field(min_length=1, max_length=2400)
    evidence: list[Evidence] = Field(min_length=1, max_length=40)


class ResolvedIssue(ModelData):
    issue: str = Field(min_length=1, max_length=1000)
    explanation: str = Field(min_length=1, max_length=1500)
    evidence: list[Evidence] = Field(min_length=1, max_length=12)


class UpdatedIssue(ModelData):
    original_issue: str = Field(min_length=1, max_length=1000)
    updated_issue: str = Field(min_length=1, max_length=1000)
    explanation: str = Field(min_length=1, max_length=1500)
    evidence: list[Evidence] = Field(min_length=1, max_length=12)


class ReanalysisProposal(ModelData):
    answer: str = Field(min_length=1, max_length=2400)
    summary: str = Field(min_length=1, max_length=2400)
    classification: Literal["substantive", "editorial", "uncertain"]
    engineering_impact: str = Field(max_length=1800)
    findings: list[ProposalFinding] = Field(min_length=1, max_length=20)
    unresolved: list[str] = Field(max_length=30)
    resolved_issues: list[ResolvedIssue] = Field(default_factory=list, max_length=30)
    updated_issues: list[UpdatedIssue] = Field(default_factory=list, max_length=30)


def now():
    return datetime.now(timezone.utc).isoformat()


def question_for(result, conclusion_id, question_id):
    question = next((q for q in result.get("questions", []) if q["id"] == question_id
                     and q["conclusion_id"] == conclusion_id), None)
    if not question:
        raise HTTPException(404, "找不到关联疑问")
    return question


def start_reanalysis(result, conclusion_id, update):
    item, signature, replay = begin(result, conclusion_id, update, "reanalysis_start")
    jobs = result.setdefault("reanalyses", [])
    if replay:
        job = next((j for j in jobs if j.get("request_id") == update.request_id), None)
        if not job:
            raise HTTPException(409, "复核请求记录不完整，请重新发起")
        return job, False
    question = question_for(result, conclusion_id, update.question_id)
    if question["status"] != "open" or question["revision"] != update.question_revision:
        raise HTTPException(409, "疑问已改变，请重新加载后复核")
    if question.get("reason") == "legacy" and not question.get("note", "").strip():
        raise HTTPException(422, "请先补充历史疑问的原因或说明，再启动 AI 复核")
    if any(j["conclusion_id"] == conclusion_id and j["status"] == "running" for j in jobs):
        raise HTTPException(409, "本条 AI 复核正在运行，请等待结果")
    job = {"id": uuid4().hex, "conclusion_id": conclusion_id, "request_id": update.request_id,
           "run_id": update.run_id, "base_revision": item["revision"],
           "question": deepcopy(question), "before": effective_conclusion(item),
           "status": "running", "progress": "正在读取关联条款、附件与原页", "created_at": now(),
           "usage": [], "proposal": None}
    jobs.append(job)
    receipt(result, update, signature, item)
    return job, True


def technical_values(text):
    # Compare numeric requirements without turning reference renumbering,
    # tolerance placement or equivalent unit spelling into a technical change.
    cleaned = re.sub(r"[表图]\s*(?:[A-Z]\s*\.?\s*)?\d+(?:[.\-－]\d+)*", "", text)
    cleaned = re.sub(r"(?:[A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+)+)\s*(?:节|条)", "", cleaned)
    units = {"kg": ("mass", Decimal(1)), "g": ("mass", Decimal('.001')),
        "mm": ("length", Decimal(1)), "cm": ("length", Decimal(10)), "m": ("length", Decimal(1000)),
        "hz": ("frequency", Decimal(1)), "khz": ("frequency", Decimal(1000)),
        "km/h": ("speed", Decimal(1)), "ms": ("time", Decimal(1)), "s": ("time", Decimal(1000)),
        "%": ("ratio", Decimal(1)), "kn": ("force", Decimal(1000)), "n": ("force", Decimal(1)),
        "°": ("angle", Decimal(1))}
    measurements = list(re.finditer(r"(\d+(?:\.\d+)?)\s*(?:±\s*(\d+(?:\.\d+)?)\s*)?(kg|mm|cm|km\s*/\s*h|kHz|Hz|kN|ms|%|g|°|s|N|m)(?![A-Za-z])", cleaned, re.I))
    values = set()
    for match in measurements:
        kind, factor = units[compact(match[3])]
        values.add(f"{kind}:{(Decimal(match[1]) * factor).normalize()}")
        if match[2] is not None:
            values.add(f"{kind}:{(Decimal(match[2]) * factor).normalize()}")
    for match in re.finditer(r'((?:[<>≤≥＜＞]?\s*\d+(?:\.\d+)?\s*[/、~～—-]\s*)+[<>≤≥＜＞]?\s*\d+(?:\.\d+)?)\s*(kg|mm|cm|km\s*/\s*h|kHz|Hz|kN|ms|%|g|°|s|N|m)(?![A-Za-z])', cleaned, re.I):
        kind, factor = units[compact(match[2])]
        values.update(f'{kind}:{(Decimal(value) * factor).normalize()}' for value in numeric_tokens(match[1]))
    # Reference numbers are not physical values. Dimensionless SWR limits are.
    for match in re.finditer(r'(?<![\d.])(?=(?:SWR\s*[<>=≤≥＜＞]+\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*[<>=≤≥＜＞]+\s*SWR))', cleaned, re.I):
        values.add('swr:' + format(Decimal(match[1] or match[2]).normalize(), 'f'))
    if not values and re.search(r"缺陷数|评分|分值", cleaned):
        return {"score:" + value for value in numeric_tokens(cleaned)}
    return values



def source_quote_text(source):
    number = source.get("number", "")
    text = source["text"]
    if source.get("method") not in {"vision", "native_page", "native_table"} and re.fullmatch(r"(?:[A-Z]\.)?\d+(?:\.\d+)*", number):
        return number + "\n" + text
    return text


def verify_proposal(proposal, sources, original):
    visible = " ".join((proposal.answer, proposal.summary, proposal.engineering_impact,
        *(finding.explanation for finding in proposal.findings),
        *(issue.explanation for issue in [*proposal.resolved_issues, *proposal.updated_issues]),
        *(issue for issue in proposal.unresolved if issue not in original.get("unresolved", []))))
    if re.search(r"\b(?:sources|source_id|unit_ids|context|metadata|member_ids|unresolved|findings?|native|substantive|editorial|uncertain)\b", visible, re.I):
        raise ValueError("复核说明须使用面向工程师的中文叙述，不得混入内部字段名或分类枚举，请用技术变化、表达调整、待核对等中文")
    all_evidence = []
    for finding in proposal.findings:
        sides = set()
        for piece in finding.evidence:
            source = sources.get(piece.source_id)
            if not source or compact(piece.quote) not in compact(source_quote_text(source)):
                raise ValueError(f"引用 {piece.source_id} 不是本次原文中的连续短引文，请逐字复制，不拼接或改写。"
                    f"当前引文：{piece.quote[:160]}；该来源开头：{source_quote_text(source)[:200] if source else '来源编号不存在'}")
            sides.add(source["side"])
            all_evidence.append(piece)
        if proposal.classification != "uncertain" and sides != {"old", "new"}:
            raise ValueError("确定技术变化或技术等价必须提供新旧两侧证据")
        for side in ("old", "new"):
            support = " ".join(source_quote_text(sources[e.source_id]) for e in finding.evidence
                               if sources[e.source_id]["side"] == side)
            unsupported = numeric_tokens(getattr(finding, side + "_requirement")) - numeric_tokens(support)
            if unsupported:
                raise ValueError(f"{'旧版' if side == 'old' else '新版'}要求包含对应侧证据未支持的数值 {sorted(unsupported)}；请引用含这些数值的原句或表格行，保持新旧版本归属")
        if proposal.classification == "editorial" and technical_values(finding.old_requirement) != technical_values(finding.new_requirement):
            raise ValueError("物理参数或公差发生变化，不能仅归为表达调整")
    original_issues = set(original.get("unresolved", []))
    resolved = set()
    for issue in proposal.resolved_issues:
        if issue.issue not in original_issues or issue.issue in resolved:
            raise ValueError("解除的未决问题必须逐字对应现有问题，且不得重复")
        for piece in issue.evidence:
            if piece.source_id not in sources or compact(piece.quote) not in compact(source_quote_text(sources[piece.source_id])):
                raise ValueError(f"解除问题“{issue.issue}”的引文 {piece.source_id} 无法定位。请逐字复制连续原文；当前引文：{piece.quote[:180]}")
            all_evidence.append(piece)
        resolved.add(issue.issue)
    updated = set()
    for issue in proposal.updated_issues:
        if issue.original_issue not in original_issues or issue.original_issue in resolved | updated:
            raise ValueError("修订的未决问题须对应现有问题，且不得同时解除或重复修订")
        if issue.updated_issue not in proposal.unresolved or issue.original_issue in proposal.unresolved:
            raise ValueError("修订问题需在仍待核对列表中保留新表述，替换旧表述而非隐藏问题")
        for piece in issue.evidence:
            if piece.source_id not in sources or compact(piece.quote) not in compact(source_quote_text(sources[piece.source_id])):
                raise ValueError(f"修订问题的引文 {piece.source_id} 无法定位，请逐字引用本次原文")
            all_evidence.append(piece)
        updated.add(issue.original_issue)
    if original_issues - set(proposal.unresolved) - resolved - updated:
        raise ValueError("现有未决问题不能无依据消失；请保留或逐项给出解除依据")
    if resolved & set(proposal.unresolved):
        raise ValueError("同一个问题不能同时标记已解决和仍待核对")
    if proposal.classification == "uncertain" and not proposal.unresolved:
        raise ValueError("待核对分类必须说明具体问题")
    supported = " ".join(source_quote_text(sources[e.source_id]) for e in all_evidence)
    if numeric_tokens(proposal.summary + " " + proposal.engineering_impact) - numeric_tokens(supported):
        raise ValueError("建议结论或工程关注含未引用原文支持的数值")
    visual_refs = {e.source_id for e in all_evidence if sources[e.source_id].get("method") == "vision"}
    if visual_refs and not any("视觉识别" in issue for issue in proposal.unresolved):
        raise ValueError("视觉识别引用需要保留原页人工核对提示")
    return proposal.model_dump()


def decide_reanalysis(result, conclusion_id, job_id, update):
    item, signature, replay = begin(result, conclusion_id, update, "reanalysis_" + job_id)
    job = next((j for j in result.get("reanalyses", []) if j["id"] == job_id and j["conclusion_id"] == conclusion_id), None)
    if not job:
        raise HTTPException(404, "找不到本次复核")
    if replay:
        return item, job, False
    if job["status"] != "ready":
        raise HTTPException(409, "此复核尚无可处理建议，或已经处理")
    if update.action == "adopt":
        question = question_for(result, conclusion_id, job["question"]["id"])
        if item["revision"] != job["base_revision"] or question["revision"] != job["question"]["revision"] or question["status"] != "open":
            raise HTTPException(409, "复核期间结论或疑问已修改，请重新复核；旧建议已保留供参考")
        proposal = job["proposal"]
        if not proposal:
            raise HTTPException(409, "本次复核尚未生成有效建议")
        before = effective_conclusion(item)
        item["reviewed_summary"] = proposal["summary"]
        item["reviewed_fields"] = {key: deepcopy(proposal[key]) for key in ("classification", "engineering_impact", "unresolved")}
        item["reviewed_findings"] = deepcopy(proposal["findings"])
        item["reviewed_fields"]["evidence"] = list({(e["source_id"], e["quote"]): deepcopy(e)
            for owner in [*proposal["findings"], *proposal.get("resolved_issues", []), *proposal.get("updated_issues", [])]
            for e in owner["evidence"]}.values())
        result.setdefault("sources", {}).update(deepcopy(job.get("added_sources", {})))
        item["status"] = "needs_edit"
        item["adopted_reanalysis_id"] = job_id
        record(result, item, "reanalysis_adopted", before)
        result["review_history"][-1]["reanalysis_id"] = job_id
        result["summary_needs_refresh"] = True
    job.update(status="adopted" if update.action == "adopt" else "retained", decided_at=now())
    receipt(result, update, signature, item)
    return item, job, True
