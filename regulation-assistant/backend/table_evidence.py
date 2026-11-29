"""Named logical tables, including verified adjacent-page continuation segments."""
import hashlib
import re

import pymupdf as fitz
from .analysis import compact

LABEL = r"[A-Z]?\s*\.?\s*\d+(?:[-－.]\d+)*|[A-Z][-－]\d+"
CAPTION = re.compile(r"^\s*表\s*(" + LABEL + r")(?=\s|[\u3400-\u9fff])\s*(.*)$")


def page_captions(page):
    rows = []
    for block in page.get_text('dict')['blocks']:
        for line in block.get('lines', []):
            text = ''.join(span['text'] for span in line['spans'])
            match = CAPTION.match(text)
            if match:
                rows.append((compact(match[1]), text.strip(), fitz.Rect(line['bbox'])))
    return rows


def clean_rows(rows, label):
    """PyMuPDF can merge preceding prose into a spurious first table row."""
    result = []
    for row in rows:
        row = [str(cell or '').strip() for cell in row]
        joined = compact(' '.join(row))
        if '表' + label in joined and sum(bool(cell) for cell in row) <= 1:
            result = []
            continue
        if any(row):
            result.append(row)
    return result


def logical_tables(sources, inspection, paths):
    """Join only a caption-owned table and its top-of-next-page continuation.

    The owning clause must itself span the continuation page; merely matching
    column counts never permits joining a different table or another clause.
    """
    pages = {(p['document'], p['page']): p for p in inspection['pages']}
    result = {}
    for owner_id, source in sources.items():
        captions = [CAPTION.match(line) for line in source.get('text', '').splitlines()]
        labels = {compact(match[1]) for match in captions if match}
        if not labels or source['document'] not in paths:
            continue
        for label in sorted(labels):
            identity = (source['document'], label, source['page'], source.get('end_page', source['page']))
            existing = next((row for row in result.values() if row['table_identity'] == list(identity)), None)
            if existing:
                existing['owner_sources'].append(owner_id)
                continue
            with fitz.open(paths[source['document']]) as pdf:
                first = None
                title = ''
                for number in range(source['page'], source.get('end_page', source['page']) + 1):
                    info = pages.get((source['document'], number))
                    if not info:
                        continue
                    caption = next((row for row in page_captions(pdf[number - 1]) if row[0] == label), None)
                    if not caption:
                        continue
                    candidates = [table for table in info['tables'] if table.get('bbox') and table['bbox'][3] > caption[2].y1]
                    if candidates:
                        first = number, min(candidates, key=lambda table: abs(table['bbox'][1] - caption[2].y1))
                        title = caption[1]
                        break
                if not first:
                    continue
                number, table = first
                rows = clean_rows(table['rows'], label)
                if not rows:
                    continue
                columns = len(rows[0])
                segments = [{'page': number, 'bbox': table['bbox'], 'rows': [row[:] for row in rows]}]
                complete = True
                # A continuation is possible only at the bottom of a page and
                # inside this clause's original physical page span.
                while number < source.get('end_page', source['page']) and table['bbox'][3] > pdf[number - 1].rect.height * .78:
                    next_number = number + 1
                    info = pages.get((source['document'], next_number))
                    candidates = [candidate for candidate in (info or {}).get('tables', [])
                        if candidate.get('bbox') and candidate['bbox'][1] < pdf[next_number - 1].rect.height * .22
                        and candidate['rows'] and all(len(row) == columns for row in candidate['rows'])]
                    if not candidates:
                        complete = False
                        break
                    following = min(candidates, key=lambda candidate: candidate['bbox'][1])
                    preceding_captions = [row for row in page_captions(pdf[next_number - 1]) if row[2].y1 <= following['bbox'][1]]
                    if preceding_captions and preceding_captions[-1][0] != label:
                        break
                    addition = clean_rows(following['rows'], label)
                    if addition and addition[0] == rows[0]:
                        addition = addition[1:]
                    if not addition:
                        break
                    segments.append({'page': next_number, 'bbox': following['bbox'], 'rows': addition})
                    rows.extend(addition)
                    number, table = next_number, following
                text = title + '\n' + '\n'.join(' | '.join(row) for row in rows)
                digest = hashlib.sha256((str(identity) + text).encode()).hexdigest()[:18]
                key = 'logical-table-' + digest
                result[key] = {**source, 'id': key, 'number': '表' + label, 'text': text, 'method': 'logical_table',
                    'context': True, 'page': segments[0]['page'], 'end_page': segments[-1]['page'],
                    'table_identity': list(identity), 'owner_sources': [owner_id],
                    'table': {'label': '表' + label, 'caption': title, 'columns': rows[0], 'rows': rows[1:],
                              'segments': segments, 'complete': complete}}
    return result
