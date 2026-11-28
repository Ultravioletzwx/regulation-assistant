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
