"""Actual roof-strength PDFs: chapter boundaries must beat shared page boundaries."""
from pathlib import Path
import unittest
from backend.analysis import parse_document

SAMPLES = Path(__file__).resolve().parents[2] / 'Codex_法规AI交接包/测试法规/C-IASI'
NEW = SAMPLES / '2026/车内乘员安全/车内乘员安全指数测试评价规程（2026版）.pdf'


class RoofScope(unittest.TestCase):
    def test_automatic_scope_keeps_only_roof_test_and_rating_with_complete_continuation(self):
        rows, _ = parse_document({'id': 'new', 'name': NEW.name, 'role': 'new'}, NEW, 'roof_strength')
        self.assertEqual({r.group for r in rows}, {'roof_test', 'roof_rating'})
        self.assertTrue(all(r.number == 'G.1' or r.number.startswith('G.1.') or r.number == '4.4.1' or r.number.startswith('4.4.1.') for r in rows))
        self.assertFalse(any('气帘触发' in r.text or '鞭打' in r.text for r in rows))
        table = next(r for r in rows if r.number == '4.4.1.2')
        self.assertEqual((table.page, table.end_page), (71, 72))
        self.assertIn('3.50', table.text)
        self.assertIn('较差', table.text)
        self.assertIn('白车身', next(r for r in rows if r.number == 'G.1').text)

    def test_standalone_old_test_and_rating_are_recognized(self):
        for word, group in [('试验', 'roof_test'), ('评价', 'roof_rating')]:
            path = next((SAMPLES / '2023').glob('*车顶强度' + word + '*pdf'))
            rows, _ = parse_document({'id': word, 'name': path.name, 'role': 'old'}, path, 'roof_strength')
            self.assertEqual({r.group for r in rows}, {group})

    def test_manual_section_root_excludes_shared_page_neighbors(self):
        rows, _ = parse_document({'id': 'new', 'name': NEW.name, 'role': 'new', 'pages': [71, 72],
                                 'section_roots': ['4.4.1']}, NEW, 'manual')
        self.assertTrue(rows)
        self.assertTrue(all(r.number == '4.4.1' or r.number.startswith('4.4.1.') for r in rows))
        self.assertIn('3.50', rows[-1].text)
        self.assertFalse(any('气帘' in r.text or '鞭打' in r.text for r in rows))

    def test_shared_page_visual_regions_exclude_neighbor_chapters(self):
        from dataclasses import asdict
        from backend.document_evidence import inspect_pages, apply_scope_regions
        rows, _ = parse_document({'id': 'new', 'name': NEW.name, 'role': 'new'}, NEW, 'roof_strength')
        sources = {str(i): {**asdict(row), 'side': 'new'} for i, row in enumerate(rows)}
        inspection = inspect_pages(sources, [{'id': 'new', 'name': NEW.name}], {'new': NEW}, limit=20)
        apply_scope_regions(inspection, {'new': ['G.1', '4.4.1']}, sources, {'new': NEW})
        text = '\n'.join(source['text'] for source in inspection['sources'].values())
        self.assertNotIn('气帘触发', text)
        self.assertNotIn('鞭打', text)
        self.assertNotRegex(text, r'(?m)^G\.2\s')
        self.assertIn('3.50', text)
        self.assertIn('较差', text)
        self.assertTrue(all(page.get('clips') for page in inspection['pages']))

    def test_known_list_bullet_is_not_a_corrupt_formula(self):
        from backend.analysis import UNRECOGNIZED_GLYPH
        self.assertFalse(UNRECOGNIZED_GLYPH.search('\uf06c 加载压板横向距离≤10 mm'))
        self.assertTrue(UNRECOGNIZED_GLYPH.search('OLC=\uf0f2 无法读取的公式'))

    def test_actual_embedded_diagrams_are_exact_pixel_matches_across_versions(self):
        from dataclasses import asdict
        from backend.document_evidence import inspect_pages, apply_scope_regions, match_embedded_figures
        old = next((SAMPLES / '2023').glob('*车顶强度试验*pdf'))
        sources, documents, paths = {}, [], {'old': old, 'new': NEW}
        for side, path in paths.items():
            doc = {'id': side, 'name': path.name, 'role': side}
            documents.append(doc)
            clauses, _ = parse_document(doc, path, 'roof_strength')
            for row in clauses:
                sources[str(len(sources))] = {**asdict(row), 'side': side}
        inspection = inspect_pages(sources, documents, paths, limit=20)
        apply_scope_regions(inspection, {'new': ['G.1', '4.4.1']}, sources, paths)
        match_embedded_figures(inspection, paths)
        matched = [row for page in inspection['pages'] for row in page.get('identical_figures', []) if row['side'] == 'old']
        self.assertEqual(len(matched), 5)
        self.assertEqual({row['counterpart_page'] for row in matched}, {171, 172, 173})
        self.assertTrue(all(len(row['pixel_sha256']) == 64 for row in matched))
