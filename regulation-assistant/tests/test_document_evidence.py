"""Physical-page identity, cross-page budgeting and original-file preservation."""
import hashlib
from pathlib import Path
import tempfile
import unittest
import pymupdf as fitz
from backend.document_evidence import inspect_pages, page_image, planned_pages


class DocumentEvidence(unittest.TestCase):
    def test_page_budget_keeps_both_sides_and_reports_omitted_pages(self):
        sources = {'s1': {'document': 'old', 'page': 2, 'end_page': 8, 'side': 'old'},
                   's2': {'document': 'new', 'page': 10, 'end_page': 12, 'side': 'new'}}
        pages, truncated = planned_pages(sources, 4)
        self.assertTrue(truncated)
        self.assertEqual(pages, [('old', 2, 'old'), ('new', 10, 'new'), ('old', 3, 'old'), ('new', 11, 'new')])

    def test_cross_page_sources_stay_separate_and_original_is_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'evidence.pdf'
            with fitz.open() as pdf:
                for text in ('Clause 1 continued table header', 'Clause 1 continued table row 1650 kg'):
                    pdf.new_page().insert_text((50, 60), text)
                pdf.save(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            report = inspect_pages({'s1': {'document': 'doc', 'page': 1, 'end_page': 2, 'side': 'new'}},
                [{'id': 'doc', 'name': 'evidence.pdf'}], {'doc': path})
            self.assertEqual(len(report['sources']), 2)
            self.assertIn('1650', report['sources']['page-doc-2']['text'])
            self.assertNotIn('1650', report['sources']['page-doc-1']['text'])
            self.assertIn('low_text', report['pages'][0]['flags'])
            self.assertTrue(page_image(path, 2).startswith('data:image/jpeg;base64,'))
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
