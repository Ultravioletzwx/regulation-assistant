"""New-analysis enrichment preserves source identity and truthfully tracks coverage."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.corpus_evidence import prepare_corpus_evidence


class CorpusEvidence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root / 'immutable.pdf'
        self.pdf.write_bytes(b'fixture fingerprint input; native extraction is controlled in these contracts')
        self.corpus = {'sources': {'s1': {'id': 's1', 'document': 'doc', 'filename': 'source.pdf',
            'page': 1, 'end_page': 1, 'side': 'new', 'number': '4.2', 'text': '评级要求见图4及公式'}},
            'units': [{'id': 1, 'sources': ['s1'], 'context': [], 'group': 'rating'}], 'metadata': {}, 'digest': 'original'}
        self.report = {'pages': [{'document': 'doc', 'page': 1, 'side': 'new', 'source_id': 'page-doc-1',
            'flags': ['table', 'formula'], 'tables': [{'rows': [['评级', '优秀', '较差'], ['限值', '0', '6']]}]}],
            'sources': {'page-doc-1': {'id': 'page-doc-1', 'document': 'doc', 'filename': 'source.pdf',
                'number': '原页1', 'page': 1, 'end_page': 1, 'side': 'new', 'text': '原页正文', 'method': 'native_page'}}, 'warnings': []}
        self.docs = [{'id': 'doc', 'name': 'source.pdf'}]

    def tearDown(self): self.temp.cleanup()
    def run_prepare(self):
        return prepare_corpus_evidence(self.corpus, self.docs, {'doc': self.pdf}, self.root / 'cache')

    def test_native_columns_and_visual_context_are_added_without_overwriting_original(self):
        visual = {'visual-unique': {**self.report['sources']['page-doc-1'], 'id': 'visual-unique',
            'method': 'vision', 'text': '原页视觉识别结果'}}
        original = copy.deepcopy(self.corpus)
        with patch('backend.corpus_evidence.inspect_pages', return_value=self.report), patch('backend.corpus_evidence.visual_read', return_value=(visual, [{'model': 'fixture'}], [])):
            result = self.run_prepare()
        self.assertEqual(self.corpus, original)
        self.assertEqual(result['sources']['s1'], original['sources']['s1'])
        self.assertIn('优秀 | 较差', result['sources']['table-page-doc-1']['text'])
        self.assertIn('visual-unique', result['units'][0]['context'])
        self.assertNotIn('visual_unresolved', result['units'][0])
        self.assertEqual(result['metadata']['evidence_inspection']['native_tables'], 1)

    def test_cached_original_page_recognition_is_not_called_again(self):
        visual = {'visual-unique': {**self.report['sources']['page-doc-1'], 'id': 'visual-unique', 'method': 'vision'}}
        with patch('backend.corpus_evidence.inspect_pages', return_value=self.report), patch('backend.corpus_evidence.visual_read', return_value=(visual, [{'model': 'fixture'}], [])) as worker:
            first = self.run_prepare(); second = self.run_prepare()
        self.assertEqual(worker.call_count, 1)
        self.assertEqual(first['digest'], second['digest'])
        self.assertTrue(second['metadata']['evidence_inspection']['cache_reused'])
        self.assertEqual(second['inspection_usage'], [])

    def test_failed_vision_preserves_native_data_and_exposes_specific_unresolved_pages(self):
        with patch('backend.corpus_evidence.inspect_pages', return_value=self.report), patch('backend.corpus_evidence.visual_read', side_effect=ValueError('connection')) as worker:
            result = self.run_prepare(); self.run_prepare()
        self.assertEqual(worker.call_count, 2)
        self.assertTrue(result['units'][0]['visual_unresolved'])
        self.assertIn('第1页', result['units'][0]['visual_unresolved'][0])
        self.assertTrue(result['metadata']['evidence_inspection']['warnings'])
        self.assertIn('table-page-doc-1', result['sources'])
