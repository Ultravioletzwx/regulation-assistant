"""Contract checks for AI evidence, scope coverage, and synthesis."""

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from backend.interpretation import BatchResult, Evidence, Synthesis, verified_findings, verified_synthesis, make_batches, numeric_tokens, analysis_prompt_fingerprint, batch_fingerprint


class InterpretationContracts(unittest.TestCase):
    def setUp(self):
        self.sources = {
            "s1": {"side": "old", "number": "6.1.1", "filename": "旧版.pdf", "text": "壁障总质量为 1400 kg ±20 kg。"},
            "s2": {"side": "new", "number": "D.6.1.1", "filename": "新版.pdf", "text": "壁障总质量为 1650 kg ±20 kg。"},
        }
        self.units = [{"id": 1, "group": "test", "sources": ["s1", "s2"], "context": []}]
        self.finding = {"unit_ids": [1], "classification": "substantive", "topic": "barrier", "title": "壁障质量变化",
                        "old_requirement": "1400 kg ±20 kg", "new_requirement": "1650 kg ±20 kg",
                        "explanation": "质量调整，公差延续。", "engineering_impact": "核对壁障配置。", "unresolved": [],
                        "evidence": [{"source_id": source, "quote": data["text"]} for source, data in self.sources.items()]}

    def test_evidence_and_complete_coverage_are_required(self):
        result = BatchResult.model_validate({"findings": [self.finding]})
        self.assertEqual(len(verified_findings(result, self.units, self.sources)), 1)
        result.findings[0].evidence[1].quote = "壁障总质量为 1700 kg"
        with self.assertRaisesRegex(ValueError, "摘录"):
            verified_findings(result, self.units, self.sources)

    def test_missing_or_duplicate_unit_is_rejected(self):
        result = BatchResult.model_validate({"findings": [self.finding, self.finding]})
        with self.assertRaisesRegex(ValueError, "覆盖"):
            verified_findings(result, self.units, self.sources)

    def test_requirement_cannot_invent_a_number_missing_from_its_evidence(self):
        result = BatchResult.model_validate({"findings": [self.finding]})
        result.findings[0].new_requirement = "壁障质量为 1700 kg"
        with self.assertRaisesRegex(ValueError, "无对应摘录支持的数字"):
            verified_findings(result, self.units, self.sources)

    def test_table_cell_whitespace_preserves_individual_grade_values(self):
        self.assertEqual(numeric_tokens("缺陷数 0    1    2    4"), {"0", "1", "2", "4"})
        self.assertEqual(numeric_tokens("≤15   ≤22.5    ≤30    >30"), {"15", "22.5", "30"})

    def test_single_side_cannot_be_declared_substantive(self):
        result = BatchResult.model_validate({"findings": [self.finding]})
        result.findings[0].evidence = result.findings[0].evidence[:1]
        with self.assertRaisesRegex(ValueError, "两侧"):
            verified_findings(result, self.units, self.sources)

    def test_unrelated_source_cannot_be_used_as_opposite_version(self):
        sources = {**self.sources, "unrelated": {"side": "old", "text": "车辆准备章节"}}
        result = BatchResult.model_validate({"findings": [self.finding]})
        result.findings[0].evidence.append(Evidence(source_id="unrelated", quote="车辆准备章节"))
        result = BatchResult.model_validate(result.model_dump())
        with self.assertRaisesRegex(ValueError, "无关条款"):
            verified_findings(result, self.units, sources)

    def test_editorial_with_unresolved_equivalence_stays_visible(self):
        result = BatchResult.model_validate({"findings": [self.finding]})
        result.findings[0].classification = "editorial"
        result.findings[0].unresolved = ["引用附件正文缺失，无法确认技术内容相同"]
        rows = verified_findings(result, self.units, self.sources)
        self.assertEqual(rows[0]["classification"], "uncertain")

    def test_conclusion_review_metrics_persist_and_reject_stale_revision(self):
        from fastapi.testclient import TestClient
        from backend import main

        with tempfile.TemporaryDirectory() as directory, patch.object(main, "DATA", Path(directory)), TestClient(main.app) as client:
            state = {"status": "ready", "run_id": "run1", "summary": "概览", "conclusions": [
                {"id": "c1", "summary": "质量改变", "status": "pending", "revision": 0, "review_note": ""}
            ], "metrics": {"events": [], "review_actions": 0, "interaction_actions": 0, "changed_characters": 0}}
            with main.connection() as db:
                main.save(db, {"id": "trial", "interpretation": state})
            base = "/api/tasks/trial/interpretation"
            event = client.post(base + "/events", json={"run_id": "run1", "action": "topic_open", "target": "barrier"})
            self.assertEqual(event.json()["interaction_actions"], 1)
            update = {"run_id": "run1", "revision": 0, "status": "approved"}
            self.assertEqual(client.patch(base + "/conclusions/c1", json=update).status_code, 200)
            self.assertEqual(client.patch(base + "/conclusions/c1", json=update).status_code, 409)
            result = client.get(base).json()
            self.assertEqual(result["metrics"]["review_actions"], 1)
            self.assertEqual(result["metrics"]["changed_characters"], 0)
            update.update(revision=1, summary="质量改变并已核对", review_note="已检查")
            self.assertEqual(client.patch(base + "/conclusions/c1", json=update).status_code, 200)
            result = client.get(base).json()
            self.assertEqual(result["conclusions"][0]["reviewed_summary"], update["summary"])
            self.assertGreater(result["metrics"]["changed_characters"], 0)
            self.assertTrue(result["summary_needs_refresh"])
            update["run_id"] = "oldrun"
            self.assertEqual(client.patch(base + "/conclusions/c1", json=update).status_code, 409)
            with patch.object(main, "regenerate_overview", return_value=({"summary": "更新后的概览", "highlights": [], "topics": []}, [])):
                self.assertEqual(client.post(base + "/overview").status_code, 202)
            result = client.get(base).json()
            self.assertEqual(result["summary"], "更新后的概览")
            self.assertFalse(result["summary_needs_refresh"])
            self.assertEqual(result["conclusions"][0]["reviewed_summary"], update["summary"])

            def edit_during_refresh(_result):
                with main.connection() as db:
                    task = main.read(db, "trial")
                    task["interpretation"]["conclusions"][0]["revision"] += 1
                    main.save(db, task)
                return {"summary": "过时的概览", "highlights": [], "topics": []}, []

            with patch.object(main, "regenerate_overview", side_effect=edit_during_refresh):
                self.assertEqual(client.post(base + "/overview").status_code, 202)
            result = client.get(base).json()
            self.assertEqual(result["summary"], "更新后的概览")
            self.assertEqual(result["summary_refresh_status"], "outdated")
            failure = ValueError("fixture summary validation")
            failure.model_usage = [{"usage": {"total_tokens": 3}}]
            with patch.object(main, "regenerate_overview", side_effect=failure):
                self.assertEqual(client.post(base + "/overview").status_code, 202)
            failed = client.get(base).json()
            self.assertEqual(failed["summary"], "更新后的概览")
            self.assertTrue(failed["summary_needs_refresh"])
            self.assertEqual(failed["summary_refresh_status"], "failed")
            self.assertEqual(failed["usage"][-1]["usage"]["total_tokens"], 3)


    def test_real_mpdb_mixed_reference_has_both_referenced_contexts(self):
        from backend.main import SAMPLES, sample_files
        from backend.analysis import compare, parse_document
        from backend.interpretation import build_corpus

        paths, documents, parsed = {}, [], {"old": [], "new": []}
        for index, (side, path) in enumerate(sample_files()):
            document = {"id": f"d{index}", "name": path.name, "role": side, "suffix": ".pdf"}
            documents.append(document)
            paths[document["id"]] = path
            sections, _ = parse_document(document, path, "mpdb")
            parsed[side].extend(sections)
        path = SAMPLES / "2023" / "车内乘员安全指数-前排假人及座椅调节规程（2023版）.pdf"
        documents.append({"id": "front", "name": path.name, "role": "reference_old", "suffix": ".pdf"})
        paths["front"] = path
        task = {"documents": documents, "changes": compare(parsed["old"], parsed["new"])}
        corpus = build_corpus(task, paths)
        sources = corpus["sources"]
        unit = next(unit for unit in corpus["units"] if any(sources[ref]["number"] == "E.4.4.1" for ref in unit["sources"]))
        context = {(sources[ref]["side"], sources[ref]["number"]) for ref in unit["context"]}
        self.assertIn(("old", "3.4"), context)
        self.assertIn(("new", "L.1.3.4"), context)
        self.assertEqual({unit['id'] for unit in corpus['units']} | {row['unit_id'] for row in corpus['metadata']['excluded_nontechnical_units']}, {row['id'] for row in task['changes']})
        self.assertTrue(all('仅章节标题' in row['reason'] for row in corpus['metadata']['excluded_nontechnical_units']))
        # Extended requirements keep a numbered candidate despite low text similarity.
        for number in ("E.4.2", "E.4.6.2"):
            candidate = next(unit for unit in corpus["units"] if any(sources[ref]["side"] == "new" and sources[ref]["number"] == number for ref in unit["sources"]))
            self.assertTrue(any(sources[ref]["side"] == "old" and sources[ref]["number"] == number[2:] for ref in candidate["context"]))
        self.assertTrue(any(item["number"] == "L.1" for item in corpus["metadata"]["available_sections"]))

    def test_batch_boundaries_keep_paired_sources_together(self):
        corpus = {"sources": self.sources, "units": self.units + [{**self.units[0], "id": 2, "group": "rating"}]}
        batches = make_batches(corpus, limit=10)
        self.assertEqual([[unit["id"] for unit in batch] for batch in batches], [[1], [2]])
        self.assertEqual(batches[0][0]["sources"], ["s1", "s2"])

    def synthesis(self):
        return Synthesis.model_validate({
            "summary": "壁障质量调整。", "highlights": [{"text": "质量变化", "member_ids": ["f1"]}],
            "topics": [{"topic": "barrier", "summary": "核对壁障质量。"}],
            "conclusions": [{"member_ids": ["f1"], "classification": "substantive", "topic": "barrier",
                             "title": "质量变化", "summary": "1400 kg 调整为 1650 kg", "engineering_impact": "核对模型。"}],
        })

    def test_synthesis_cannot_hide_substantive_change_as_editorial(self):
        result = self.synthesis()
        self.assertEqual(verified_synthesis(result, [{**self.finding, "id": "f1"}])["summary"], "壁障质量调整。")
        result.conclusions[0].classification = "editorial"
        with self.assertRaisesRegex(ValueError, "实质变化"):
            verified_synthesis(result, [{**self.finding, "id": "f1"}])

    def test_synthesis_requires_traceable_highlights(self):
        result = self.synthesis()
        result.highlights[0].member_ids = ["invented"]
        with self.assertRaisesRegex(ValueError, "无证据"):
            verified_synthesis(result, [{**self.finding, "id": "f1"}])

    def test_synthesis_cannot_introduce_a_new_numeric_threshold(self):
        result = self.synthesis()
        result.conclusions[0].summary = "壁障质量调整为 1700 kg"
        with self.assertRaisesRegex(ValueError, "未支持的数字"):
            verified_synthesis(result, [{**self.finding, "id": "f1"}])

    def test_synthesis_may_reference_unchanged_context(self):
        result = self.synthesis()
        result.conclusions[0].member_ids.append("context")
        findings = [{**self.finding, "id": "f1"}, {**self.finding, "id": "context", "classification": "unchanged"}]
        self.assertEqual(len(verified_synthesis(result, findings)["conclusions"]), 1)

    def test_synthesis_cannot_omit_a_pending_technical_question(self):
        result = self.synthesis()
        findings = [{**self.finding, "id": "f1"}, {**self.finding, "id": "pending", "classification": "uncertain"}]
        with self.assertRaisesRegex(ValueError, "pending"):
            verified_synthesis(result, findings)

    def test_topic_aggregation_reuses_validated_checkpoints(self):
        from backend.interpretation import run_interpretation, OverviewUpdate
        corpus = {"sources": self.sources, "units": self.units, "digest": "fixture", "metadata": {}}
        calls, saved = [], []
        finding = {**self.finding, "id": "b1f1"}
        synthesis = self.synthesis()
        synthesis.conclusions[0].member_ids = ["b1f1"]
        synthesis.highlights[0].member_ids = ["b1f1"]

        class FakeClient:
            def __init__(self, **kwargs):
                self.model, self.usage = "fixture-model", []

            def request(self, instruction, payload, schema, verify):
                calls.append(schema.__name__)
                self.usage.append({"usage": {"total_tokens": 10}})
                if schema is BatchResult:
                    return verify(BatchResult.model_validate({'findings': [self_finding]}))
                if schema is Synthesis:
                    return verify(synthesis)
                return verify(OverviewUpdate.model_validate({key: value for key, value in synthesis.model_dump().items() if key != "conclusions"}))

        self_finding = self.finding
        cached = {"analysis_prompt": analysis_prompt_fingerprint(), "digest": "fixture", "model": "fixture-model", "plan": [[1]], "batch_fingerprints": {"0": batch_fingerprint(self.units, self.sources, {})}, "batches": {"0": [finding]}, "usage": []}
        with patch("backend.interpretation.ModelClient", FakeClient):
            result = run_interpretation(corpus, saved.append, cached)
            self.assertEqual(calls, ["Synthesis", "OverviewUpdate"])
            calls.clear()
            resumed = run_interpretation(corpus, saved.append, result["checkpoint"])
            self.assertEqual(calls, ["OverviewUpdate"])
            self.assertEqual(resumed["coverage"]["analyzed_units"], 1)
            self.assertEqual(len(saved[-1]["topic_synthesis"]), 1)
            calls.clear()
            updated = {**corpus, "digest": "new-metadata-digest"}
            run_interpretation(updated, saved.append, result["checkpoint"])
            self.assertEqual(calls, ["OverviewUpdate"])
            calls.clear()
            with patch('backend.interpretation.ANALYSIS_INSTRUCTION', 'updated-analysis-prompt'):
                run_interpretation(corpus, saved.append, result['checkpoint'])
            self.assertEqual(calls, ['BatchResult', 'OverviewUpdate'])
            calls.clear()
            with patch('backend.interpretation.SYNTHESIS_INSTRUCTION', 'updated-synthesis-prompt'):
                run_interpretation(corpus, saved.append, result['checkpoint'])
            self.assertEqual(calls, ['Synthesis', 'OverviewUpdate'])
            calls.clear()
            changed = {**corpus, 'metadata': {'scope': 'roof_strength', 'evidence_inspection': {'cache_reused': True}}}
            refreshed = run_interpretation(changed, saved.append, result['checkpoint'])
            self.assertEqual(calls, ['BatchResult', 'Synthesis', 'OverviewUpdate'])
            calls.clear()
            changed['metadata']['evidence_inspection']['cache_reused'] = False
            run_interpretation(changed, saved.append, refreshed['checkpoint'])
            self.assertEqual(calls, ['OverviewUpdate'])

    def test_compressed_model_context_preserves_exact_source_permissions(self):
        from backend.interpretation import model_units
        units = [{'id': 1, 'sources': ['a'], 'context': ['b', 'c']},
                 {'id': 2, 'sources': ['b'], 'context': ['a', 'c']},
                 {'id': 3, 'sources': ['c'], 'context': []}]
        payload = model_units(units)
        self.assertEqual(len(payload['context_groups']), 1)
        for before, after in zip(units, payload['units']):
            allowed = set(after['sources'] + after['context'] + payload['context_groups'].get(after.get('context_group'), []))
            self.assertEqual(allowed, set(before['sources'] + before['context']))
        self.assertEqual(units[0]['context'], ['b', 'c'])

    def test_shared_context_budget_is_counted_once_and_coordination_spans_groups(self):
        from backend.interpretation import coordination_groups
        corpus = {'sources': {'s1': {'text': 'a' * 80}}, 'units': [
            {'id': 1, 'group': 'test', 'sources': ['s1'], 'context': []},
            {'id': 2, 'group': 'test', 'sources': ['s1'], 'context': []},
            {'id': 3, 'group': 'rating', 'sources': ['s1'], 'context': []}]}
        batches = make_batches(corpus, limit=100)
        self.assertEqual([[u['id'] for u in batch] for batch in batches], [[1, 2], [3]])
        self.assertEqual([[u['id'] for u in group] for group in coordination_groups(corpus, batches)], [[1, 2, 3]])

    def test_cross_batch_coordination_is_verified_and_preserves_initial_findings(self):
        from backend.interpretation import run_interpretation, OverviewUpdate
        units = self.units + [{'id': 2, 'group': 'rating', 'sources': ['s1', 's2'], 'context': []}]
        corpus = {'sources': self.sources, 'units': units, 'digest': 'cross-groups', 'metadata': {}}
        initial = [{**self.finding, 'id': 'b1f1'}, {**self.finding, 'unit_ids': [2], 'id': 'b2f1'}]
        checked = {**self.finding, 'unit_ids': [1, 2]}
        synthesis = self.synthesis()
        synthesis.conclusions[0].member_ids = ['k1f1']
        synthesis.highlights[0].member_ids = ['k1f1']
        calls, saved = [], []
        class FakeClient:
            def __init__(self, **kwargs): self.model, self.usage = 'fixture', []
            def request(self, instruction, payload, schema, verify):
                calls.append(schema.__name__)
                if schema is BatchResult:
                    self_outer.assertEqual(len(payload['initial_findings']), 2)
                    return verify(BatchResult.model_validate({'findings': [checked]}))
                if schema is Synthesis: return verify(synthesis)
                return verify(OverviewUpdate.model_validate({k: v for k, v in synthesis.model_dump().items() if k != 'conclusions'}))
        self_outer = self
        cached = {'analysis_prompt': analysis_prompt_fingerprint(), 'model': 'fixture', 'digest': 'cross-groups', 'plan': [[1], [2]],
                  'batch_fingerprints': {'0': batch_fingerprint(units[:1], self.sources, {}), '1': batch_fingerprint(units[1:], self.sources, {})},
                  'batches': {'0': [initial[0]], '1': [initial[1]]}, 'usage': []}
        with patch('backend.interpretation.ModelClient', FakeClient):
            result = run_interpretation(corpus, saved.append, cached)
            self.assertEqual(len(result['initial_findings']), 2)
            self.assertEqual(result['findings'][0]['unit_ids'], [1, 2])
            self.assertEqual(result['coverage']['analyzed_units'], 2)
            self.assertTrue(result['checkpoint']['coordination'])
            calls.clear()
            run_interpretation(corpus, saved.append, result['checkpoint'])
            self.assertEqual(calls, ['OverviewUpdate'])
            calls.clear()
            result['checkpoint']['coordination']['0']['findings'][0]['evidence'][0]['quote'] = '不在原文的错误摘录'
            run_interpretation(corpus, saved.append, result['checkpoint'])
            self.assertEqual(calls, ['BatchResult', 'OverviewUpdate'])

    def test_overview_refresh_respects_current_reviewed_values(self):
        from backend.interpretation import OverviewUpdate, verified_overview
        original = self.synthesis().model_dump()
        rows = original.pop("conclusions")
        data = OverviewUpdate.model_validate(original)
        data.summary = "调整为 1700 kg"
        with self.assertRaisesRegex(ValueError, "未支持的数字"):
            verified_overview(data, rows)
        rows[0]["summary"] = "工程师核对为1700 kg"
        self.assertEqual(verified_overview(data, rows)["summary"], "调整为 1700 kg")
        data.summary = "工程师修改后的summary作为本次审核结果，状态pending。"
        with self.assertRaisesRegex(ValueError, "提示语"):
            verified_overview(data, rows)


    def test_network_failover_stays_within_official_aihubmix_host(self):
        import httpx
        from backend.interpretation import ModelClient
        for endpoint, expected in (("https://aihubmix.com/v1/chat/completions", "https://api.aihubmix.com/v1/chat/completions"),
                                   ("https://company.example/v1/chat/completions", "https://company.example/v1/chat/completions")):
            with patch("backend.interpretation.configuration", return_value=(endpoint, "fixture", "test-key")), patch("backend.interpretation.time.sleep"):
                client = ModelClient(thinking=False)
                with patch.object(client, "completion", side_effect=[httpx.ConnectError("fixture"), (self.synthesis().model_dump_json(), "stop", {}, "fixture")]):
                    result = client.request("fixture", {}, Synthesis, lambda data: data.model_dump())
                self.assertEqual(client.endpoint, expected)
                self.assertEqual(result["summary"], "壁障质量调整。")
                self.assertFalse(client.usage[0]["reported_usage"])

    def test_fully_unchanged_documents_can_have_no_change_topics(self):
        result = Synthesis(summary="本范围内的文本要求延续。", highlights=[], topics=[], conclusions=[])
        self.assertEqual(verified_synthesis(result, [{**self.finding, "id": "f1", "classification": "unchanged"}])["conclusions"], [])


if __name__ == "__main__":
    unittest.main()
