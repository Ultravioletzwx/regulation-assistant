"""Vision inputs are independent of native OCR/table values and safely cached."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from backend.reanalysis_service import visual_read, VisualExtraction


class VisualEvidence(unittest.TestCase):
    def test_aliases_do_not_send_native_table_guesses_and_cache_avoids_second_call(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); pdf = root / 'original.pdf'; pdf.write_bytes(b'original document digest')
            pages = [{'document': 'doc', 'page': 1, 'side': 'new', 'source_id': 'page-doc-1',
                'flags': ['table'], 'priority': 100, 'tables': [{'rows': [['native guess', 'wrong number']]}]}]
            sources = {'page-doc-1': {'id': 'page-doc-1', 'document': 'doc', 'filename': 'original.pdf',
                'page': 1, 'end_page': 1, 'side': 'new', 'text': 'native guess', 'method': 'native_page'}}
            with patch('backend.reanalysis_service.ModelClient') as factory, patch('backend.reanalysis_service.page_image', return_value='data:image/jpeg;base64,image'):
                client = factory.return_value
                client.model = 'test-vision'; client.usage = [{'requested_model': 'test-vision'}]
                def response(instruction, payload, schema, verify):
                    self.assertEqual(payload, {'page_order': [{'source_id': 'p1', 'filename': 'original.pdf', 'side': 'new', 'page': 1}]})
                    self.assertNotIn('native guess', str(payload))
                    return verify(VisualExtraction.model_validate({'pages': [{'source_id': 'p1', 'transcription': 'Visible 1650 kg',
                        'diagram_description': '', 'tables': [], 'limitations': []}]}))
                client.request.side_effect = response
                first, usage, warnings = visual_read(pages, sources, {'doc': pdf}, root / 'cache')
                second, reused_usage, _ = visual_read(pages, sources, {'doc': pdf}, root / 'cache')
                self.assertEqual(client.request.call_count, 1)
                self.assertEqual(first, second)
                self.assertTrue(usage)
                self.assertFalse(reused_usage)
                key = next(iter(first))
                self.assertTrue(key.startswith('visual-page-doc-1-'))
                self.assertEqual(first[key]['method'], 'vision')
                self.assertEqual(first[key]['page'], 1)

    def test_visual_page_list_must_match_images_exactly(self):
        pages = [{'document': 'doc', 'page': 1, 'side': 'new', 'source_id': 'page-doc-1', 'flags': ['formula']}]
        with patch('backend.reanalysis_service.ModelClient') as factory, patch('backend.reanalysis_service.page_image', return_value='image'):
            client = factory.return_value; client.model = 'test'; client.usage = []
            client.request.side_effect = lambda instruction, payload, schema, verify: verify(VisualExtraction.model_validate({'pages': [
                {'source_id': 'another-page', 'transcription': 'wrong', 'diagram_description': '', 'tables': [], 'limitations': []}]}))
            with self.assertRaisesRegex(ValueError, '视觉识别未完成'):
                visual_read(pages, {}, {'doc': 'unused.pdf'})
