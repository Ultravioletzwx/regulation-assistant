"""Recheck contracts: evidence, concurrency and explicit engineer adoption."""
import copy
import unittest

from fastapi import HTTPException
from backend.effective import effective_conclusion
from backend.reanalysis import (ReanalysisStart, ReanalysisDecision, ReanalysisProposal,
                                start_reanalysis, decide_reanalysis, verify_proposal, technical_values)


class ReanalysisContracts(unittest.TestCase):
    def setUp(self):
        self.sources = {"s1": {"side": "old", "text": "壁障总质量为1400 kg ±20 kg。"},
                        "s2": {"side": "new", "text": "壁障总质量为1650 kg ±20 kg。"}}
        self.issue = "附件正文尚未核对"
        self.item = {"id": "c1", "title": "壁障质量", "summary": "AI原始结论", "status": "needs_edit",
                     "revision": 2, "classification": "substantive", "member_ids": ["f1"],
                     "engineering_impact": "原工程关注", "unresolved": [self.issue]}
        self.state = {"status": "ready", "run_id": "run1", "conclusions": [self.item],
                      "sources": copy.deepcopy(self.sources), "questions": [{"id": "q1", "conclusion_id": "c1",
                      "status": "open", "revision": 1, "reason": "numeric", "note": "核对质量"}],
                      "metrics": {"events": []}}
        self.payload = {"answer": "原文支持质量调整。", "summary": "壁障质量由1400 kg改为1650 kg",
                        "classification": "substantive", "engineering_impact": "核对模型配重", "unresolved": [self.issue],
                        "findings": [{"title": "质量", "old_requirement": "质量1400 kg ±20 kg",
                        "new_requirement": "质量1650 kg ±20 kg", "explanation": "质量要求调整。",
                        "evidence": [{"source_id": key, "quote": value["text"]} for key, value in self.sources.items()]}]}

    def start(self, **kwargs):
        request = ReanalysisStart(run_id="run1", revision=2, question_id="q1", question_revision=1,
                                  request_id=kwargs.pop("request_id", "start-1"), **kwargs)
        return start_reanalysis(self.state, "c1", request)

    def ready(self):
        job, _ = self.start()
        job.update(status="ready", proposal=verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item))
        return job

    def decision(self, job, **kwargs):
        return decide_reanalysis(self.state, "c1", job["id"], ReanalysisDecision(run_id="run1",
            revision=kwargs.pop("revision", self.item["revision"]), request_id="decision-1", action=kwargs.pop("action", "adopt"), **kwargs))

    def test_technical_values_ignore_clause_numbers_but_keep_tolerances_and_swr(self):
        from backend.reanalysis import technical_values
        self.assertEqual(technical_values('2.5.1 规定压板前倾5°±0.5°、外倾25°±0.5°'),
                         technical_values('G.1.1.5.1 规定压板前倾5±0.5°、外倾25±0.5°'))
        self.assertNotEqual(technical_values('质量1400±20kg，速度50km/h'),
                            technical_values('质量1400±30kg，速度50km/h'))
        self.assertEqual(technical_values('SWR≥4.00，3.50＞SWR≥3.00'), technical_values('SWR≥4，3.5＞SWR≥3'))
        self.assertNotEqual(technical_values('SWR≥4'), technical_values('SWR≥3.5'))

    def test_duplicate_start_reuses_job_and_another_request_cannot_run_in_parallel(self):
        job, created = self.start()
        self.assertTrue(created)
        replay, created = self.start()
        self.assertFalse(created)
        self.assertEqual(replay["id"], job["id"])
        with self.assertRaises(HTTPException) as caught:
            self.start(request_id="another")
        self.assertEqual(caught.exception.status_code, 409)

    def test_closed_or_edited_question_is_rejected(self):
        self.state["questions"][0]["revision"] += 1
        with self.assertRaises(HTTPException):
            self.start()

    def test_unsupported_quote_and_number_are_rejected(self):
        for mutation in ("quote", "number"):
            payload = copy.deepcopy(self.payload)
            if mutation == "quote": payload["findings"][0]["evidence"][0]["quote"] = "不存在的原文"
            else: payload["findings"][0]["new_requirement"] = "质量1700 kg"
            with self.assertRaises(ValueError):
                verify_proposal(ReanalysisProposal.model_validate(payload), self.sources, self.item)

    def test_decimal_spelling_and_superscript_do_not_create_unsupported_values(self):
        for key in self.sources:
            self.sources[key]['text'] = '评级条件为SWR≥4.00、3.50及3.00，g=9.81 m/s2，位移127 mm。'
        finding = self.payload['findings'][0]
        finding['old_requirement'] = 'SWR≥4.0、3.5及3，g=9.81 m/s²，位移127mm。'
        finding['new_requirement'] = finding['old_requirement']
        finding['evidence'] = [{'source_id': k, 'quote': v['text']} for k, v in self.sources.items()]
        self.payload.update(summary='SWR≥4、3.5及3的门槛延续。', classification='editorial')
        verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)
        finding['new_requirement'] += '限值3.6。'
        with self.assertRaisesRegex(ValueError, '3.6'):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)

    def test_numeric_technical_change_cannot_hide_as_editorial(self):
        self.payload["classification"] = "editorial"
        with self.assertRaisesRegex(ValueError, "表达调整"):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)

    def test_old_unresolved_issue_cannot_silently_disappear(self):
        self.payload["unresolved"] = []
        with self.assertRaisesRegex(ValueError, "未决问题"):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)

    def test_visual_citations_retain_manual_check(self):
        self.sources["s2"]["method"] = "vision"
        with self.assertRaisesRegex(ValueError, "视觉识别"):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)
        self.payload["unresolved"].append("视觉识别结果仍需对照原页核对")
        verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)

    def test_adoption_preserves_original_and_question_until_confirmation(self):
        job = self.ready()
        self.assertEqual(self.item["summary"], "AI原始结论")
        item, saved, changed = self.decision(job)
        self.assertTrue(changed)
        self.assertEqual(item["summary"], "AI原始结论")
        self.assertEqual(effective_conclusion(item)["summary"], self.payload["summary"])
        self.assertEqual(item["status"], "needs_edit")
        self.assertEqual(self.state["questions"][0]["status"], "open")
        self.assertEqual(saved["status"], "adopted")
        _, _, changed = self.decision(job, revision=2)
        self.assertFalse(changed)
        self.assertEqual(len(self.state["review_history"]), 1)

    def test_stale_proposal_cannot_override_new_engineer_edit(self):
        job = self.ready()
        self.item["revision"] += 1
        self.item["reviewed_summary"] = "工程师刚刚修改"
        with self.assertRaises(HTTPException) as caught:
            self.decision(job)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.item["reviewed_summary"], "工程师刚刚修改")

    def test_retain_does_not_change_interpretation_or_close_question(self):
        job = self.ready()
        original = copy.deepcopy(self.item)
        self.decision(job, action="retain")
        self.assertEqual(self.item, original)
        self.assertEqual(job["status"], "retained")
        self.assertEqual(self.state["questions"][0]["status"], "open")

    def test_failed_job_has_no_adoptable_proposal(self):
        job, _ = self.start()
        job["status"] = "failed"
        with self.assertRaises(HTTPException):
            self.decision(job)

    def test_internal_model_field_names_do_not_leak_into_engineer_text(self):
        self.payload['answer'] = '本次 sources 已说明 substantive 变化'
        with self.assertRaisesRegex(ValueError, '中文'):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)

    def test_real_clause_heading_is_valid_evidence_but_generated_page_label_is_not(self):
        self.sources['s1']['number'] = '6.1.1'
        self.payload['findings'][0]['evidence'][0]['quote'] = '6.1.1 ' + self.sources['s1']['text']
        verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)
        self.sources['s1']['number'] = '原页 1 视觉识别'
        self.sources['s1']['method'] = 'vision'
        self.payload['findings'][0]['evidence'][0]['quote'] = '原页 1 视觉识别 ' + self.sources['s1']['text']
        with self.assertRaisesRegex(ValueError, '引文'):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)

    def test_partially_resolved_issue_can_be_reworded_with_evidence_and_remain_open(self):
        self.payload['unresolved'] = ['附件已定位，但适用范围尚未完全核对']
        self.payload['updated_issues'] = [{'original_issue': self.issue, 'updated_issue': self.payload['unresolved'][0],
            'explanation': '已取得部分依据，仍保留实际技术缺口。',
            'evidence': [{'source_id': 's2', 'quote': self.sources['s2']['text']}]}]
        proposal = verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)
        self.assertEqual(proposal['unresolved'], self.payload['unresolved'])
        self.payload['unresolved'] = []
        with self.assertRaisesRegex(ValueError, '仍待核对'):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)

    def test_resolution_only_visual_evidence_stays_visible_and_keeps_original_page_check(self):
        self.sources['visual-only'] = {'side': 'new', 'text': '附件给出配重定义。', 'method': 'vision'}
        self.payload['resolved_issues'] = [{'issue': self.issue, 'explanation': '已定位附件中的定义。',
            'evidence': [{'source_id': 'visual-only', 'quote': '附件给出配重定义。'}]}]
        self.payload['unresolved'] = []
        with self.assertRaisesRegex(ValueError, '视觉识别'):
            verify_proposal(ReanalysisProposal.model_validate(self.payload), self.sources, self.item)
        self.payload['unresolved'] = ['视觉识别结果仍需对照原页核对。']
        job = self.ready()
        self.decision(job)
        refs = effective_conclusion(self.item)['evidence']
        self.assertIn('visual-only', {piece['source_id'] for piece in refs})

    def test_requirement_signature_ignores_reference_and_tolerance_formatting(self):
        self.assertEqual(technical_values('表9：质量1400kg ±20kg'), technical_values('表4-30：质量1400±20 kg'))
        self.assertEqual(technical_values('采样20 kHz'), technical_values('采样20000 Hz'))
        self.assertEqual(technical_values('限值≤15/≤22.5/≤30cm'), technical_values('限值≤15cm/≤22.5cm/≤30cm'))
        self.assertNotEqual(technical_values('表9缺陷数0/1/2/4'), technical_values('表4-30缺陷数0/1/2/6'))


if __name__ == "__main__":
    unittest.main()
