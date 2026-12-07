"""Local PDF reading and comparison shared by the application and development diagnostics."""
import hashlib, json, re, unicodedata
from collections import Counter

import fitz
import pdfplumber

from ai_assist.evidence import page_meta, value_of

EXPECTED = '1725eebbb4884f59c9e945727df14436e64d53aa5e09b8fc3aed276b96ecbc5b'
VERSION = '2026 건설공사표준품셈 원문(정오표 1차 반영)'
STATES = ('정상 후보', '불일치 발견', '추가 검증 필요', '추출 실패', '사용자 검토 및 승인 완료')
NORMAL, MISMATCH, REVIEW, FAILED, APPROVED = STATES
REPRESENTATION = {'whitespace', 'linebreak', 'merged_cell'}  # same content, different layout

QUOTES = str.maketrans({c: "'" for c in '‘’‚‛“”„"`´'} | {c: '~' for c in '∼〜～'} | {c: 'ø' for c in 'Ø⌀φΦ'}
                       | {c: '·' for c in '・･‧∙'})
UNIT_PAREN = re.compile(r'\((인|대|개|㎡|m2|m|mm|㎜|%|kw|ton|kg/m|㎏/m)\)$')


def sha256_file(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def sha256_json(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def characters(text):
    return Counter(re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)))


def cell_difference(a, b):
    """None if equal, else the kind. Only whitespace/line layout and merged-cell None/'' count as representation."""
    if a == b:
        return None
    if a in (None, '') and b in (None, ''):
        return 'merged_cell'
    if a in (None, '') or b in (None, ''):
        return 'missing_cell'
    if re.sub(r'\s+', '', a) == re.sub(r'\s+', '', b):
        return 'linebreak' if a.count('\n') != b.count('\n') else 'whitespace'
    return 'content'


def compare_grids(left, right, where):
    if len(left) != len(right) or any(len(a) != len(b) for a, b in zip(left, right)):
        return [{'location': where, 'kind': 'structure', 'left': [len(r) for r in left], 'right': [len(r) for r in right]}]
    return [{'location': f'{where}/r{i}/c{j}', 'kind': kind, 'left': a, 'right': b}
            for i, (ra, rb) in enumerate(zip(left, right)) for j, (a, b) in enumerate(zip(ra, rb))
            if (kind := cell_difference(a, b))]


def plumber_table(page, bbox):
    """pdfplumber's own cell segmentation inside the table area. The PDF's tables have no outer vertical
    borders, so the outer lines are given explicitly; the crop is padded so the bottom rule is kept."""
    x0, y0, x1, y1 = bbox
    return page.crop((x0 - 2, y0 - 2, x1 + 2, y1 + 2), strict=False).extract_table(
        {'explicit_vertical_lines': [x0, x1]}) or []


def page_status(text, other, differences, tables):
    if not text.strip() or not other.strip():
        return FAILED
    if any(d['kind'] not in REPRESENTATION for d in differences):
        return MISMATCH
    if differences or any(c is None for t in tables for row in t for c in row):
        return REVIEW  # merged cells or layout differences: a person checks the structure
    return NORMAL


def extract(path, pages, expected_sha256=EXPECTED):
    digest = sha256_file(path)
    if digest != expected_sha256:
        raise ValueError('원본 버전 SHA-256 불일치')
    result = {'sha256': digest, 'version': VERSION, 'pages': [],
              'extractors': {'pymupdf': fitz.VersionBind, 'pdfplumber': pdfplumber.__version__},
              'limitations': ['두 추출기가 같은 텍스트 레이어를 읽으므로 원문 인쇄 자체의 오탈자나 공통 오독은 놓친다',
                              '표 영역은 PyMuPDF가 찾은 위치를 쓰고 칸 분할만 각자 한다. 둘 다 놓친 표는 이 비교로 찾지 못한다',
                              '자동 승인 없음']}
    with fitz.open(path) as doc, pdfplumber.open(path) as alternate:
        for number in pages:
            p, q = doc[number - 1], alternate.pages[number - 1]
            text, other = p.get_text(sort=True), q.extract_text() or ''
            found = p.find_tables().tables
            tables = [t.extract() for t in found]
            other_tables = [plumber_table(q, t.bbox) for t in found]
            differences = []
            for i, (a, b) in enumerate(zip(tables, other_tables)):
                differences += compare_grids(a, b, f'PDF/{number}/t{i + 1}')
            own = len(q.find_tables())
            if own != len(found):
                differences.append({'location': f'PDF/{number}', 'kind': 'table_count', 'left': len(found), 'right': own})
            if characters(text) != characters(other):
                differences.append({'location': f'PDF/{number}/text', 'kind': 'text_chars',
                                    'left': dict(characters(text) - characters(other)),
                                    'right': dict(characters(other) - characters(text))})
            item = {'pdf_page': number, 'printed_page': page_meta(doc, number)['printed_page'],
                    'page_type': 'text_with_images' if text.strip() and p.get_images() else 'text' if text.strip() else 'image_or_empty',
                    'text': text, 'alternate_text': other, 'tables': tables, 'alternate_tables': other_tables,
                    'table_boxes': [[round(v, 2) for v in t.bbox] for t in found],
                    'differences': differences, 'difference_kinds': dict(Counter(d['kind'] for d in differences)),
                    'adjacent_pages_to_review': [n for n in (number - 1, number + 1) if 1 <= n <= len(doc)]}
            item['status'] = page_status(text, other, differences, tables)
            item['fingerprint'] = fingerprint(digest, item, result['extractors'])
            result['pages'].append(item)
    return result


def canon(s, label=True):
    """NFKC, case, quote/tilde/diameter/middle-dot variants, whitespace. Labels also drop list separators.
    Values never use this; notes keep commas, slashes and dots."""
    s = unicodedata.normalize('NFKC', str(s)).translate(QUOTES).casefold()
    return re.sub(r'[\s,/·]+' if label else r'\s+', '', s)


def comp_variants(c, unit=None):
    """A '(unit)' suffix may be dropped only when it is the cell's own unit (TASK-008B scorer fix): '보온공(인)' = '보온공'
    for a 인 cell, but '수량(㎡)' is never the '수량' column of a 인 cell."""
    k = canon(c)
    out = {k, re.sub(r'^\d+\.(?!\d)', '', k)}  # '1. 기기류' -> '기기류', never '1.5 이하' -> '5 이하'
    for v in list(out):
        m = UNIT_PAREN.search(v)
        if m and unit and canon(m.group(1)) == canon(unit):
            out.add(v[:m.start()])
    return {v for v in out if v}


def comp_in(gt_comp, cand_comps, unit=None):
    alts = gt_comp if isinstance(gt_comp, list) else [gt_comp]
    want = set().union(*(comp_variants(a, unit) for a in alts))
    return any(comp_variants(c, unit) & want for c in cand_comps)


def path_in(gt_path, cand_path, unit=None, cand_unit=None):
    """Every ground-truth label is in the candidate path (a unit label may sit in the candidate's unit field), or both
    paths are the same characters split differently ('고무발포보온재 발포폴리에틸렌보온재' as one or two headers)."""
    comps = list(cand_path) + ([cand_unit] if cand_unit else [])
    if all(comp_in(x, comps, unit) for x in gt_path):
        return True
    flat = all(isinstance(x, str) for x in gt_path)
    return flat and bool(gt_path) and canon(''.join(gt_path)) == canon(''.join(cand_path))


def norm_value(value, unit):
    number, percent = value_of(str(value))
    if number is not None:
        return number, percent or unit
    return unicodedata.normalize('NFKC', str(value)).strip(), unit


def _unit_ok(gt, cand):
    if gt.get('calculation_status') == 'unit_review':
        return False
    if not gt['unit']:
        return True
    if cand['unit'] and canon(cand['unit']) == canon(gt['unit']):
        return True
    return cand['unit'] is None and any(canon(c) == canon(gt['unit']) for c in cand['col'])  # unit kept in the header path


def match_cells(gts, cands):
    """Each ground-truth cell -> status. Candidates are located by labels only, never by value."""
    results, used = [], set()
    for g in gts:
        pool = [i for i, c in enumerate(cands) if c['page'] == g['page']
                and (c.get('code') is None or g['table'].startswith(c['code'] + ':'))  # a reading bound to one source section
                and path_in(g['row'], c['row'], g['unit']) and path_in(g['col'], c['col'], g['unit'], c.get('unit'))]
        if pool:
            extra = {i: len(cands[i]['row']) + len(cands[i]['col']) for i in pool}
            pool = [i for i in pool if extra[i] == min(extra.values())]  # most specific label match
        values = {norm_value(cands[i]['value'], None)[0] for i in pool}
        want = norm_value(g['value'], g['unit'])[0]
        res = {'gt': g, 'candidates': [cands[i].get('id', i) for i in pool]}
        if len(values) > 1:
            res['status'] = 'ambiguous'
            res['got'] = sorted(values)
        elif pool and values == {want}:
            res['status'] = 'match' if len(pool) == 1 else 'match_merged'
            sub_rows = {tuple(map(str, x['row'])) for x in gts if x['table'] == g['table'] and x['page'] == g['page']
                        and len(x['row']) > len(g['row']) and x['row'][:len(g['row'])] == g['row']}
            if len(pool) == 1 and sub_rows and len(cands[pool[0]]['row']) > len(g['row']):
                res['status'] = 'merged_single_row'  # a value spanning several rows was given to one of them only
            res['unit_ok'] = all(_unit_ok(g, {**cands[i], 'unit': norm_value(cands[i]['value'], cands[i]['unit'])[1]}) for i in pool)
        elif pool:
            res['status'] = 'wrong_value'
            res['got'] = values.pop()
        else:
            same_col = [c for c in cands if c['page'] == g['page'] and path_in(g['col'], c['col'], g['unit'], c.get('unit'))
                        and norm_value(c['value'], None)[0] == want]
            anywhere = [c for c in cands if c['page'] == g['page'] and norm_value(c['value'], None)[0] == want]
            res['status'] = 'row_label_mismatch' if same_col else 'value_elsewhere' if anywhere else 'missing'
        used.update(pool)
        results.append(res)
    pages = {g['page'] for g in gts}
    unmatched = [c for i, c in enumerate(cands) if i not in used and c['page'] in pages]
    return results, unmatched


NUMBER = re.compile(r'\d+(?:\.\d+)?')
DASH = {'-', '–', '—', '−'}


def _lines(cell):
    return [x.strip() for x in str(cell or '').split('\n') if x.strip()]


def grid_columns(grid):
    """(header texts per column, data rows). Data starts at the first row holding a line that is only a number."""
    start = next((i for i, row in enumerate(grid) if any(NUMBER.fullmatch(x) for c in row for x in _lines(c))), len(grid))
    heads = []
    for c in range(max((len(r) for r in grid), default=0)):
        parts = []
        for r in range(start):
            k = c
            while k > 0 and not grid[r][k]:  # a header spanning several columns is stored in its first column
                k -= 1
            if grid[r][k]:
                parts.append(grid[r][k])
        heads.append(parts)
    return heads, grid[start:]


def label_column(grid, col):
    """True if the AI column path is exactly the printed header of one of the first two (row label) columns."""
    heads, data = grid_columns(grid)
    want = canon(''.join(col))
    rows = range(len(grid) - len(data))
    return bool(want) and any(canon(''.join(grid[r][c] or '' for r in rows)) == want for c in range(min(2, len(heads))))


def printed_cell(grid, row, col):
    """Printed text at (row label, column header), located by labels only: every hit in this grid, [] if not located.
    In side-by-side halves a value column belongs to the nearest repeated label column on its left."""
    heads, data = grid_columns(grid)
    if not heads or not row or not col:
        return []
    names = sorted(c for c in range(len(heads)) if c == 0 or grid[0][c] and grid[0][c] == grid[0][0])
    found = []
    for line in data:
        for lc in names:
            labels = _lines(line[lc])
            hits = [i for i, x in enumerate(labels) if canon(x) == canon(row[-1])]
            if len(hits) != 1:
                continue
            for c in range(lc + 1, len(line)):
                if c in names:
                    break
                values = _lines(line[c])
                if len(values) == len(labels) and any(comp_in(col[-1], [h]) for h in heads[c]):
                    found.append(values[hits[0]])
    return found


def fingerprint(pdf_sha, item, extractors):
    return sha256_json({'pdf_sha256': pdf_sha, 'page': item['pdf_page'], 'text': item['text'],
                        'alternate_text': item['alternate_text'], 'tables': item['tables'],
                        'alternate_tables': item['alternate_tables'], 'extractors': extractors})
