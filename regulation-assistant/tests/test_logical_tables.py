from dataclasses import asdict
from pathlib import Path
import unittest
from backend.analysis import parse_document
from backend.document_evidence import inspect_pages
from backend.table_evidence import logical_tables

SAMPLES = Path(__file__).resolve().parents[2] / 'Codex_法规AI交接包/测试法规/C-IASI'


class LogicalTables(unittest.TestCase):
    def collect(self, path, role, wanted):
        doc = {'id': role, 'name': path.name, 'role': role}
        clauses, _ = parse_document(doc, path, 'roof_strength')
        owner = next(clause for clause in clauses if clause.number == wanted)
        source = {**asdict(owner), 'id': 's1', 'side': role}
        inspection = inspect_pages({'s1': source}, [doc], {role: path})
        return logical_tables({'s1': source}, inspection, {role: path})

    def test_actual_2026_table_joins_all_five_grade_rows_and_no_neighbor_table(self):
        path = SAMPLES / '2026/车内乘员安全/车内乘员安全指数测试评价规程（2026版）.pdf'
        tables = self.collect(path, 'new', '4.4.1.2')
        self.assertEqual(len(tables), 1)
        source = next(iter(tables.values()))
        self.assertEqual(source['number'], '表4-40')
        self.assertEqual((source['page'], source['end_page']), (71, 72))
        self.assertEqual(len(source['table']['rows']), 5)
        self.assertEqual([len(part['rows']) for part in source['table']['segments']], [3, 3])
        self.assertIn('3.50＞SWR≥3.00', source['text'])
        self.assertIn('较差', source['text'])
        self.assertNotIn('气帘', source['text'])
        self.assertNotIn('4-41', source['text'])
        self.assertTrue(source['table']['complete'])

    def test_actual_2023_table_removes_prose_falsely_merged_into_header(self):
        path = next((SAMPLES / '2023').glob('*车顶强度评价*pdf'))
        source = next(iter(self.collect(path, 'old', '2').values()))
        self.assertEqual(len(source['table']['rows']), 5)
        self.assertNotIn('126.9', source['text'])
        self.assertIn('第一侧', source['table']['columns'][0])
        from backend.interpretation_exports import source_image
        image, region = source_image(source, path)
        self.assertGreater(len(image), 1000)
        self.assertGreater(region['segments'][0]['bbox'][1], 500)
