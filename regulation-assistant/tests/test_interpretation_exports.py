"""PPT snapshots use effective reviews, preserve provenance and native editability."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import pymupdf as fitz
from fastapi import HTTPException
from pptx import Presentation
from backend.interpretation_exports import PresentationRequest, export_presentation, make_snapshot, source_image


class InterpretationPresentation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root / 'source.pdf'
        with fitz.open() as pdf:
            pdf.new_page().insert_text((60, 80), 'Barrier mass 1400 kg / 1650 kg, tolerance 20 kg')
            pdf.save(self.pdf)
        self.sources = {side: {'id': side, 'document': side, 'filename': side + '.pdf',
            'number': '6.1.1', 'page': 1, 'end_page': 1, 'side': side, 'text': '质量1400 kg和1650 kg，公差20 kg'} for side in ('old', 'new')}
        self.finding = {'id': 'f1', 'unit_ids': [1], 'title': '壁障质量', 'old_requirement': '质量1400 kg ±20 kg',
            'new_requirement': '质量1650 kg ±20 kg', 'explanation': '质量要求调整',
            'evidence': [{'source_id': side, 'quote': self.sources[side]['text']} for side in self.sources]}
        self.item = {'id': 'c1', 'revision': 3, 'title': '壁障质量调整', 'topic': 'barrier', 'classification': 'substantive',
            'summary': '旧AI说明', 'reviewed_summary': '工程师已修正：壁障质量由1400 kg调整为1650 kg，公差20 kg。',
            'engineering_impact': '核对壁障模型配重', 'review_note': '保留原页核对意见', 'status': 'approved',
            'unresolved': ['标定技术文件待核对'], 'member_ids': ['f1'], 'evidence': self.finding['evidence']}
        self.task = {'id': 'export-test', 'title': 'MPDB新旧法规解读', 'old_version': '2023', 'new_version': '2026',
            'condition': 'MPDB', 'documents': [], 'changes': [{'id': 1, 'old': {'text': self.sources['old']['text']},
            'new': {'text': self.sources['new']['text']}, 'fields': [{'name': '壁障质量', 'old': '1400', 'new': '1650', 'unit': 'kg',
                'old_tolerance': '±20 kg', 'new_tolerance': '±20 kg'}]}],
            'interpretation': {'status': 'ready', 'run_id': 'run1', 'summary': '过时的整体摘要', 'sources': self.sources,
                'findings': [self.finding], 'conclusions': [self.item], 'questions': [], 'highlights': []}}

    def tearDown(self): self.temp.cleanup()
    def options(self, **kwargs):
        return PresentationRequest(run_id='run1', revisions={item['id']: item['revision'] for item in self.task['interpretation']['conclusions']}, **kwargs)
    def export(self, **kwargs):
        return export_presentation(self.task, self.options(**kwargs), self.root / 'exports', {'old': self.pdf, 'new': self.pdf})

    def test_current_review_native_tables_images_and_source_snapshot(self):
        before = hashlib.sha256(self.pdf.read_bytes()).hexdigest()
        output, snapshot = self.export()
        deck = Presentation(output)
        text = '\n'.join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
        normalized = ''.join(text.split())
        self.assertIn(''.join(self.item['reviewed_summary'].split()), normalized)
        self.assertNotIn('旧AI说明', text)
        self.assertNotIn('过时的整体摘要', text)
        self.assertIn('标定技术文件待核对', normalized)
        self.assertTrue(any(shape.has_table for slide in deck.slides for shape in slide.shapes))
        self.assertTrue(any(shape.shape_type == 13 for slide in deck.slides for shape in slide.shapes))
        self.assertEqual(snapshot['conclusions'][0]['revision'], 3)
        self.assertEqual(snapshot['scope'], 'confirmed')
        self.assertEqual(before, hashlib.sha256(self.pdf.read_bytes()).hexdigest())
        self.assertEqual(json.loads(output.with_suffix('.json').read_text(encoding='utf-8'))['output_sha256'], hashlib.sha256(output.read_bytes()).hexdigest())
        with zipfile.ZipFile(output) as package:
            self.assertEqual(len(package.namelist()), len(set(package.namelist())))
        self.assertTrue(all('snapshot_digest' in slide.notes_slide.notes_text_frame.text for slide in list(deck.slides)[2:]))

    def test_unrelated_same_page_graphic_does_not_replace_cited_requirement(self):
        from io import BytesIO
        from PIL import Image
        image = BytesIO(); Image.new('RGB', (240, 180), 'blue').save(image, format='PNG')
        path = self.root / 'page-with-unrelated-figure.pdf'
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((60, 80), 'Barrier total mass is 1650 kg plus or minus 20 kg.')
            page.insert_image(fitz.Rect(60, 300, 500, 600), stream=image.getvalue())
            pdf.save(path)
        _, region = source_image({'document': 'new', 'page': 1, 'end_page': 1}, path,
            'Barrier total mass is 1650 kg plus or minus 20 kg.')
        self.assertEqual(region['kind'], '原页引文局部')
        self.assertLess(region['bbox'][3], 150)

    def test_named_table_crop_stops_before_standalone_next_clause_number(self):
        path = self.root / 'table-and-following-clauses.pdf'
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((60, 80), '表4-30', fontname='china-s')
            page.insert_text((60, 120), '0     1     2     6')
            page.insert_text((60, 160), '4.2.4.1.2')
            page.insert_text((60, 190), 'Unrelated following requirement')
            pdf.save(path)
        _, region = source_image({'document': 'new', 'page': 1, 'end_page': 1}, path, '表4-30 缺陷数0/1/2/6')
        self.assertEqual(region['kind'], '原页表格局部')
        self.assertLess(region['bbox'][3], 160)

    def test_confirmed_filter_and_draft_preserve_question_status(self):
        other = {**copy.deepcopy(self.item), 'id': 'c2', 'status': 'needs_edit', 'summary': '待核对项目'}
        other.pop('reviewed_summary')
        self.task['interpretation']['conclusions'].append(other)
        self.task['interpretation']['questions'] = [{'id': 'q2', 'conclusion_id': 'c2', 'status': 'open', 'reason': 'numeric', 'note': '数值待核对'}]
        confirmed = make_snapshot(self.task, self.options())
        self.assertEqual([row['id'] for row in confirmed['conclusions']], ['c1'])
        draft = make_snapshot(self.task, self.options(scope='draft'))
        self.assertEqual(len(draft['conclusions']), 2)
        self.assertEqual(draft['questions'][0]['note'], '数值待核对')

    def test_stale_revision_empty_scope_and_invalid_ids_rejected(self):
        options = self.options()
        options.revisions['c1'] = 2
        with self.assertRaises(HTTPException) as caught: make_snapshot(self.task, options)
        self.assertEqual(caught.exception.status_code, 409)
        for ids in ([], ['missing'], ['c1', 'c1']):
            with self.assertRaises(HTTPException): make_snapshot(self.task, self.options(conclusion_ids=ids))
        self.item['status'] = 'pending'
        with self.assertRaises(HTTPException): make_snapshot(self.task, self.options())

    def test_adopted_proposal_uses_new_findings_and_never_old_parameter_rows(self):
        self.item['reviewed_findings'] = [{**self.finding, 'old_requirement': '复核旧要求', 'new_requirement': '复核新要求'}]
        self.item['reviewed_fields'] = {'engineering_impact': '复核工程关注', 'unresolved': ['复核未决事项'], 'classification': 'uncertain'}
        output, snapshot = self.export(include_evidence=False)
        text = ''.join(shape.text for slide in Presentation(output).slides for shape in slide.shapes if shape.has_text_frame)
        self.assertIn('复核旧要求', text)
        self.assertIn('复核新要求', text)
        self.assertIn('复核工程关注', text)
        self.assertFalse(any(row['layout'] == 'parameters' for row in snapshot['slides']))

    def test_v2_follows_reference_colors_typography_and_frame(self):
        from backend.interpretation_exports import TEMPLATE, TEMPLATE_INFO
        info = json.loads(TEMPLATE_INFO.read_text(encoding='utf-8'))
        self.assertEqual(info['version'], 2)
        self.assertEqual(info['colors']['green'], '#10362D')
        self.assertEqual(info['colors']['pale'], '#EAF1EA')
        self.assertEqual(info['colors']['warm'], '#F7ECD9')
        deck = Presentation(TEMPLATE)
        self.assertEqual((deck.slide_width, deck.slide_height), (15240000, 8572500))
        self.assertEqual(len(deck.slides), 10)
        for slide in deck.slides:
            shapes = {shape.name: shape for shape in slide.shapes}
            self.assertEqual(shapes['ra:title'].left, 64 * 9525)
            self.assertEqual(shapes['ra:title'].text_frame.paragraphs[0].runs[0].font.size.pt, 32)
            self.assertEqual(str(shapes['结论底栏'].fill.fore_color.rgb), '10362D')
            self.assertGreater(shapes['ra:page'].top, shapes['结论底栏'].top + shapes['结论底栏'].height)
        output, snapshot = self.export(include_evidence=False)
        self.assertEqual(snapshot['template_version'], 2)
        self.assertFalse(any('【' in shape.text for slide in Presentation(output).slides for shape in slide.shapes if shape.has_text_frame))

    def test_long_current_summary_is_paginated_without_losing_content(self):
        self.item['reviewed_summary'] = ''.join(f'这是第{index}项工程师修正后的具体要求。' for index in range(120))
        output, snapshot = self.export(include_evidence=False)
        deck = Presentation(output)
        body = ''.join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame and shape.name == 'ra:body')
        self.assertIn(''.join(self.item['reviewed_summary'].split()), ''.join(body.split()))
        self.assertLessEqual(snapshot['appendix_start_slide'], 8)
        appendix = list(deck.slides)[snapshot['appendix_start_slide'] - 1:]
        self.assertGreater(len(appendix), 2)
        self.assertTrue(any('附录' in shape.text for slide in appendix for shape in slide.shapes if shape.name == 'ra:title'))
        for slide in deck.slides:
            for shape in slide.shapes:
                self.assertGreaterEqual(shape.left, 0)
                self.assertLessEqual(shape.top + shape.height, deck.slide_height)
