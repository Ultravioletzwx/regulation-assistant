"""Reference titles locate actual sections, not every clause mentioning a title."""
import unittest
from unittest.mock import patch
from backend.reanalysis_service import recheck_context
from backend.document_evidence import planned_pages


class ReferenceRetrieval(unittest.TestCase):
    def test_named_attachment_heading_and_children_are_found_without_irrelevant_mentions(self):
        old = {'id': 's1', 'document': 'old', 'filename': 'old.pdf', 'number': '4.4.1', 'page': 6, 'end_page': 6,
               'side': 'old', 'context': False, 'text': '按照《前排假人及座椅调节规程》调整座椅。'}
        new = {**old, 'id': 's2', 'document': 'new', 'filename': 'new.pdf', 'number': 'E.4.4.1', 'page': 150,
               'end_page': 150, 'side': 'new', 'text': '按照L1.3.4调整座椅。座椅应将头枕调整到实车MPDB工况位置。'}
        item = {'id': 'c1', 'member_ids': ['f1'], 'summary': '核对头枕要求', 'title': '头枕位置',
                'evidence': [{'source_id': 's1'}, {'source_id': 's2'}]}
        docs = [{'id': 'old', 'name': 'old.pdf', 'suffix': '.pdf', 'role': 'old'},
                {'id': 'new', 'name': 'new.pdf', 'suffix': '.pdf', 'role': 'new'}]
        task = {'documents': docs, 'interpretation': {'sources': {'s1': old, 's2': new},
                'findings': [{'id': 'f1', 'unit_ids': [1]}]}}
        corpus = {'sources': {'s1': old, 's2': new}, 'units': [{'id': 1, 'sources': ['s1', 's2'], 'context': []}], 'metadata': {}}
        def sections(doc, path):
            if doc['id'] == 'old': return []
            def part(number, page, text):
                return {'document': 'new', 'filename': 'new.pdf', 'number': number, 'page': page, 'end_page': page, 'text': text}
            return [part('A.2.3.1', 94, '详细调整参见《前排假人及座椅调节规程》。'),
                    part('L.1', 283, '前排假人及座椅调节规程'),
                    part('L.1.3.7', 297, '头枕位置与头部接触条件')]
        with patch('backend.reanalysis_service.build_corpus', return_value=corpus), patch('backend.reanalysis_service.referenced_sections', side_effect=sections):
            sources, _ = recheck_context(task, item, {'old': 'old.pdf', 'new': 'new.pdf'})
        self.assertTrue(any(row['number'] == 'L.1.3.7' for row in sources.values()))
        self.assertFalse(any(row['number'] == 'A.2.3.1' for row in sources.values()))
        pages, _ = planned_pages(sources, 4)
        self.assertIn(('new', 150, 'new'), pages)
        self.assertIn(('new', 297, 'new'), pages)

    def test_question_page_table_and_section_hints_retrieve_scoped_evidence(self):
        base = {'document': 'new', 'filename': 'new.pdf', 'side': 'new', 'context': False}
        first = {**base, 'id': 's1', 'number': '4.4.1', 'page': 71, 'end_page': 71, 'text': '车顶强度评价'}
        continuation = {**base, 'id': 's2', 'number': '4.4.1.2', 'page': 71, 'end_page': 72, 'text': '表4-40 评级续行'}
        outside = {**base, 'id': 's3', 'number': 'G.1.2', 'page': 174, 'end_page': 174, 'text': '照片要求'}
        item = {'id': 'c1', 'title': '车顶评级', 'summary': '核对评级表', 'member_ids': ['f1'], 'evidence': [{'source_id': 's1'}]}
        task = {'documents': [{'id': 'new', 'name': 'new.pdf', 'suffix': '.pdf', 'role': 'new'}],
                'interpretation': {'sources': {'s1': first}, 'findings': [{'id': 'f1', 'unit_ids': [1]}]}}
        corpus = {'sources': {'s1': first, 's2': continuation, 's3': outside}, 'units': [
            {'id': 1, 'sources': ['s1'], 'context': []}], 'metadata': {}}
        for note in ('请核对第72页的续行', '请核对表4-40的续行', '请核对4.4.1.2条的续行'):
            with self.subTest(note=note), patch('backend.reanalysis_service.build_corpus', return_value=corpus), patch('backend.reanalysis_service.referenced_sections', return_value=[]):
                sources, _ = recheck_context(task, item, {'new': 'new.pdf'}, {'note': note})
                self.assertTrue(any(row['number'] == '4.4.1.2' and row['end_page'] == 72 for row in sources.values()))
                self.assertFalse(any(row['number'] == 'G.1.2' for row in sources.values()))
