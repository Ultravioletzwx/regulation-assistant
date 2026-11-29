"""Enrich new analyses with page-local native tables and bounded visual evidence."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from .analysis import UNRECOGNIZED_GLYPH
from .document_evidence import inspect_pages, apply_scope_regions, match_embedded_figures
from .table_evidence import logical_tables
from .reanalysis_service import visual_read, vision_model, VISUAL_INSTRUCTION


def prepare_corpus_evidence(corpus, documents, paths, cache_directory):
    original = deepcopy(corpus)
    primary_ids = {source for unit in corpus["units"] for source in unit["sources"]}
    primary = {key: value for key, value in corpus["sources"].items() if key in primary_ids}
    hashes = {key: hashlib.sha256(Path(path).read_bytes()).hexdigest() for key, path in paths.items()}
    fingerprint = hashlib.sha256(json.dumps({"version": 3, "sources": primary, "documents": hashes,
        "scope_roots": corpus['metadata'].get('scope_roots_by_document', {}),
        "vision_model": vision_model(), "vision_instruction": hashlib.sha256(VISUAL_INSTRUCTION.encode()).hexdigest()}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    cache_path = Path(cache_directory) / (fingerprint + ".json")
    cached = None
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            cached = None
    if cached:
        inspection, visual, usage, warnings = cached["inspection"], cached["visual"], [], cached["warnings"]
        reused = True
    else:
        inspection = inspect_pages(primary, documents, paths, limit=80)
        apply_scope_regions(inspection, corpus['metadata'].get('scope_roots_by_document', {}), primary, paths)
        match_embedded_figures(inspection, paths)
        logical = logical_tables(primary, inspection, paths)
        complete_pages = {(source['document'], segment['page']) for source in logical.values() if source['table']['complete'] for segment in source['table']['segments']}
        for page in inspection['pages']:
            if (page['document'], page['page']) in complete_pages:
                page['flags'] = [flag for flag in page['flags'] if flag != 'table']
        warnings = list(inspection["warnings"])
        native = inspection["sources"]
        try:
            visual, usage, visual_warnings = visual_read(inspection["pages"], {**primary, **native}, paths)
            warnings.extend(visual_warnings)
        except ValueError as exc:
            visual, usage = {}, getattr(exc, "model_usage", [])
            warnings.append("复杂原页的视觉识别未完成，涉及图形、公式的技术等价性仍需核对；可重试原页复核。")
        reused = False
        # A failed visual pass must be retried rather than becoming a permanent cache hit.
        if visual or not any(page["flags"] for page in inspection["pages"]):
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps({"inspection": inspection, "visual": visual,
                "warnings": warnings, "original_usage": usage}, ensure_ascii=False), encoding="utf-8")
    page_index = {(page["document"], page["page"]): page for page in inspection["pages"]}
    extras = logical_tables(primary, inspection, paths)
    owned_pages = {(source['document'], segment['page']) for source in extras.values()
                   for segment in source['table']['segments']}
    for key, source in inspection["sources"].items():
        page = page_index[(source["document"], source["page"])]
        if page["tables"] and (source['document'], source['page']) not in owned_pages and not corpus['metadata'].get('bounded_scope'):
            table_text = "\n\n".join("\n".join(" | ".join(row) for row in table["rows"]) for table in page["tables"])
            extras["table-" + key] = {**source, "id": "table-" + key, "text": table_text,
                "number": f"原页{source['page']}结构化表格", "method": "native_table"}
    extras.update(visual)
    original["sources"].update(extras)
    for unit in original["units"]:
        locations = {(original["sources"][ref]["document"], page)
            for ref in unit["sources"] for page in range(original["sources"][ref]["page"], original["sources"][ref]["end_page"] + 1)}
        for key, source in extras.items():
            owners = source.get('owner_sources')
            relevant = bool(set(owners) & set(unit['sources'] + unit['context'])) if owners else (source['document'], source['page']) in locations
            if relevant and key not in unit["context"]:
                unit["context"].append(key)
        issues = []
        for ref in unit["sources"]:
            source = original["sources"][ref]
            formula = bool(UNRECOGNIZED_GLYPH.search(source['text']) or re.search(r'公式|∫|∑|√[ \t]*[\dA-Za-z(]', source['text']))
            needs_visual = formula or bool(re.search(r'图\s*[A-Z]?\.?\d', source['text']))
            for page in range(source["page"], source["end_page"] + 1):
                info = page_index.get((source["document"], page))
                recognized = any(row["document"] == source["document"] and row["page"] == page for row in visual.values())
                if info and info.get('identical_figures') and not formula:
                    recognized = True
                    unit.setdefault('identical_figures', []).extend(info['identical_figures'])
                if needs_visual and not recognized:
                    issues.append(f"{source['filename']}第{page}页的相关图形或公式尚未完成视觉识别，需要核对原页")
        if issues:
            unit["visual_unresolved"] = list(dict.fromkeys(issues))
        if unit.get('identical_figures'):
            unit['identical_figures'] = list({(row['document'], row['page'], row['pixel_sha256']): row for row in unit['identical_figures']}.values())
    original["metadata"]["evidence_inspection"] = {"native_pages": len(inspection["pages"]),
        "native_tables": sum(len(page["tables"]) for page in inspection["pages"]),
        "logical_tables": sum(source.get('method') == 'logical_table' for source in extras.values()),
        "identical_figures": [row for page in inspection['pages'] for row in page.get('identical_figures', []) if row['side'] == 'old'],
        "visual_pages": len(visual), "visual_model": vision_model(), "warnings": warnings, "cache_reused": reused}
    original["inspection_usage"] = usage
    original["digest"] = hashlib.sha256(json.dumps({"sources": original["sources"], "units": original["units"]},
        ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return original
