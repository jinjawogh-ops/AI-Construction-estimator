"""Local source evidence index for the registered PDF.

Every table value and note sentence of a standard section gets a stable evidence ID tied to the
document hash, division/chapter, PDF and printed page, table number, row and column meaning,
unit and coordinates. Extraction is generic (no per-standard templates). Tables whose structure
cannot be recovered with confidence are marked 'incomplete' and are never treated as verified.

Evidence IDs:  <code>:t<table>:<r|g><row>:c<col>   (r = aligned sub-row, g = row-group value)
               <code>:n<note>
"""
from __future__ import annotations
import hashlib, json, re, unicodedata
import fitz

EXTRACTOR_VERSION = 'evidence-v6-row-alignment'
CIRCLED = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳'
NUM = re.compile(r'[-+]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)\s*%?')
FULLWIDTH_NUMBER = str.maketrans('０１２３４５６７８９，．％＋－−', '0123456789,.%+--')
DASH = frozenset(('-', '–', '—', '−'))
LABEL_HDR = re.compile(r'구분|규격|구경|종류|직종|항목|명칭|size|철판두께|적용조건', re.I)
OTHER_HEADING = re.compile(r'^\d+-\d+(?:-\d+)*\s+\S')
SHARED = -1  # label columns after the last value column apply to every panel
REFERENCE = re.compile(r'^\[\s*(참\s*고|별\s*표)\s*\]')  # reference boxes and annexed tables are not part of a note
UNIT_HDR = re.compile(r'^단위$')
BASIS = re.compile(r'^\((?:[^()]{0,8}당|단위\s*:\s*[^()]{1,12})\)$')
QUANTITY_DECLARATION = re.compile(r'^\((수량|공량|사용량)단위:([^()]{1,12})\)$')
PAREN_UNIT = re.compile(r'\(([^()]{1,12})\)\s*$')
# A trailing parenthesis is a unit only if it is one; '(글라스울)' or '(토목)' are part of the label.
UNITS = ('인', '대', '개', '개소', '조', '본', '식', '매', '장', '회', '일', '시간', '㎡', '㎥', 'm', 'm²', 'm³', 'mm', '㎜',
         'cm', 'km', 'kg', '㎏', 't', 'ton', '%', 'L', 'ℓ', 'kW', 'hr', '병', '인/Point')
OUTPUT_HEADER = re.compile(r'시공량|일(?:일)?작업량|1일작업량|dailyoutput', re.I)
SIZE_HEADER = re.compile(r'규격|구경|관경|직경|시공폭|폭|두께|높이|연장|깊이|길이|간격|크기|size', re.I)
IDENTIFIER_HEADER = re.compile(r'분류번호|코드|일련번호|순번')
COEFFICIENT_HEADER = re.compile(r'계수|시간당\(10[-−]\d+\)')
SERVICE_TIME_HEADER = re.compile(r'내용시간|연간표준가동시간')
REMARK = re.compile(r'^(?:비고|주석|\[주\]|\(주\))$')
UNKNOWN_VALUE = frozenset(('?', '미정', '미확인', '미확정', '확인필요', 'n/a'))
HEADER_RANGE = re.compile(r'^[<≤>≥≈]?[0-9.,+−-]+(?:[a-z가-힣㎡㎥㎜²³]+)?(?:[~∼～<>≤≥][0-9.,+−-]+(?:[a-z가-힣㎡㎥㎜²³]+)?)?$', re.I)
CODE_RE = re.compile(r'(?<![\d-])(\d{1,2}-\d{1,2}-\d{1,2})(?![\d-])')


def compact(s):
    return ''.join(unicodedata.normalize('NFKC', s or '').split()).casefold()


def squash(tokens):
    """Join same-line fragments; widely spaced single letters ('비 계 공') become one word."""
    toks = [t for t in tokens if t]
    if toks and all(len(t) == 1 for t in toks):
        return ''.join(toks)
    return ' '.join(toks)


def clean(s):
    return ' '.join(squash(line.split()) for line in (s or '').split('\n') if line.strip())


def value_of(text):
    t = text.translate(FULLWIDTH_NUMBER).strip()
    if not NUM.fullmatch(t):
        return None, None
    t = t.replace(',', '')
    if t.endswith('%'):
        return t[:-1].strip(), '%'
    return t, None


def _numeric_words(page, box):
    # The audit reads the word layer and Unicode decimal characters, independent of value parsing and line grouping.
    return [(tuple(w[:4]), w[4]) for w in page.get_text('words', clip=fitz.Rect(box))
            if any(ch.isdecimal() for ch in w[4])]


def _header_label(lines, group=False):
    s = compact(' '.join(ln[1] for ln in lines))
    first = s[0] if s else ''
    if group and (
        re.fullmatch(r'\d+(?:\.\d+)?(?:[~∼]\d+(?:\.\d+)?)?(?:kg/cm2)?', s)
        or re.fullmatch(r'\(\d+개소결합\)[a-z]+', s)
        or re.fullmatch(r'\d+(?:\.\d+)?kg/cm2steel및\d+(?:\.\d+)?kg/cm2주철', s)
    ):
        return True
    if HEADER_RANGE.fullmatch(s):
        return any(ch in s for ch in '∼~<>≤≥') or any(ch.isalpha() for ch in s)
    # Multiple value-like lines cannot become headers merely because extraction began farther down.
    return first.isalpha() and not any(ch in s for ch in '=×÷') and len(s) <= 72 and not any(
        all(ch.isdecimal() or ch in ',.+-−%' for ch in ln[1].strip()) for ln in lines)


def _audit_digits(page, table, rects, classifications, evidence):
    digits = _numeric_words(page, table['bbox'])
    by_col = {}
    for e in evidence:
        by_col.setdefault(e['grid_cell'], []).append(e)
    regions = []
    missing = {}
    for box, raw in digits:
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        owners = [k for k, b in rects.items() if b[0] <= x < b[2] and b[1] <= y < b[3]]
        owner = owners[0] if len(owners) == 1 else None
        matches = [e for e in by_col.get(owner, ()) if e['bbox'][0] - .25 <= x <= e['bbox'][2] + .25
                   and e['bbox'][1] - .25 <= y <= e['bbox'][3] + .25 and raw in e['raw']]
        if len(matches) == 1:
            continue  # raw, value and position already live on the evidence row
        category = classifications.get(owner, 'unresolved_value')
        if category == 'unresolved_value' and any(ch in raw for ch in '∼~～≤≥<>/×÷='):
            category = 'range_or_expression'
        regions.append({'cell': owner, 'cell_bbox': rects.get(owner), 'bbox': [round(v, 1) for v in box],
                        'raw': raw, 'category': category})
        if category in ('unresolved_value', 'range_or_expression'):
            missing[owner] = missing.get(owner, 0) + 1
    if regions:
        table['digit_regions'] = regions
    if missing:
        table['status'] = 'incomplete'
        table['reasons'].extend(f'digit coverage {cell}: {count} unverified token(s)' for cell, count in missing.items())


# ---------------------------------------------------------------- page metadata

def _edge_lines(page):
    h = page.rect.height
    out = []
    for b in page.get_text('dict')['blocks']:
        for l in b.get('lines', []):
            t = ''.join(s['text'] for s in l['spans']).strip()
            if t and l['bbox'][1] > h * 0.9:
                out.append(t)
    return out


def page_meta(doc, pno):
    """Printed page, division ('○○부문') and chapter ('제N장 …') from footers; neighbours fill gaps."""
    def parse(p):
        if not 1 <= p <= len(doc):
            return None, None, None
        printed = division = chapter = None
        for t in _edge_lines(doc[p - 1]):
            if re.fullmatch(r'\d{1,4}', t):
                printed = int(t)
            elif t.endswith('부문'):
                division = t
            elif re.match(r'제\d+장\s*\S', t):
                chapter = t
        return printed, division, chapter
    printed, division, chapter = parse(pno)
    for nb in (pno - 1, pno + 1):
        _, d, c = parse(nb)
        division = division or d
        chapter = chapter or c
    return {'printed_page': printed, 'division': division, 'chapter': chapter}


def is_footer(page, bbox, text):
    return bbox[1] > page.rect.height * 0.9 and (re.fullmatch(r'\d{1,4}', text) or text.endswith('부문')
                                                  or re.match(r'제\d+장', text))


# ---------------------------------------------------------------- section bounds

def section_bounds(doc, index_db, page, code):
    rows = index_db.execute('SELECT page,y,code,title FROM headings ORDER BY page,y').fetchall()
    i = next(i for i, r in enumerate(rows) if r[0] == page and r[2] == code)
    p0, y0, _, title = rows[i]
    p1, y1 = rows[i + 1][:2] if i + 1 < len(rows) else (len(doc), doc[-1].rect.height)
    parts = []
    for n in range(p0, p1 + 1):
        p = doc[n - 1]
        rect = fitz.Rect(0, max(0, y0 - 1) if n == p0 else 0, p.rect.width,
                         max(0, y1 - 1) if n == p1 else p.rect.height)
        if rect.height >= 1:
            parts.append((n, rect))
    return title, parts


# ---------------------------------------------------------------- tables

def _cluster(vals, tol=1.5):
    out = []
    for v in sorted(vals):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def _lines(page, rect):
    """Text lines inside a cell, merged by baseline: [(y_center, text, bbox)]."""
    r = fitz.Rect(rect)
    r = fitz.Rect(r.x0 + 0.5, r.y0 + 0.5, r.x1 - 0.5, r.y1 - 0.5)
    frags = []
    for b in page.get_text('dict', clip=r)['blocks']:
        for l in b.get('lines', []):
            t = ''.join(s['text'] for s in l['spans']).strip()
            if t:
                frags.append(((l['bbox'][1] + l['bbox'][3]) / 2, l['bbox'][0], t, l['bbox']))
    frags.sort()
    merged = []
    for y, x, t, bb in frags:
        if merged and abs(merged[-1][0] - y) <= 2.0:
            merged[-1][1].append((x, t))
            m = merged[-1][2]
            merged[-1][2] = (min(m[0], bb[0]), min(m[1], bb[1]), max(m[2], bb[2]), max(m[3], bb[3]))
        else:
            merged.append([y, [(x, t)], tuple(bb)])
    return [(round(y, 1), squash([t for _, t in sorted(parts)]), [round(v, 1) for v in bb])
            for y, parts, bb in merged]


def _table_model(page, t):
    """Owner grid for merged cells. Returns (owners, rects, nrows, ncols) or raises ValueError."""
    rows = t.rows
    ncol = t.col_count
    rects = {}
    for r, row in enumerate(rows):
        for c, cell in enumerate(row.cells):
            if cell is not None:
                rects[(r, c)] = cell
    xs = _cluster([v for cell in rects.values() for v in (cell[0], cell[2])])
    ys = _cluster([v for cell in rects.values() for v in (cell[1], cell[3])])
    if len(xs) != ncol + 1 or len(ys) != len(rows) + 1:
        raise ValueError('grid boundaries do not match row/column count')
    owners = [[None] * ncol for _ in rows]
    for (r, c), cell in rects.items():
        cols = [i for i in range(ncol) if xs[i] >= cell[0] - 1.5 and xs[i + 1] <= cell[2] + 1.5]
        rws = [i for i in range(len(rows)) if ys[i] >= cell[1] - 1.5 and ys[i + 1] <= cell[3] + 1.5]
        for i in rws:
            for j in cols:
                owners[i][j] = (r, c)
    if any(o is None for row in owners for o in row):
        raise ValueError('uncovered grid position')
    return owners, rects, len(rows), ncol


def _numeric_cell(lines):
    return bool(lines) and all(value_of(t)[0] is not None for _, t, _ in lines)


def _mixed_cell(lines):
    return (any(value_of(t)[0] is not None for _, t, _ in lines)
            and any(t in DASH for _, t, _ in lines)
            and all(t in DASH or value_of(t)[0] is not None for _, t, _ in lines))


def _coordinate_alignment(lines, labels):
    """Each printed value or dash must have exactly one distinct label on its baseline."""
    matched = []
    for line in lines:
        hits = [i for i, label in enumerate(labels) if abs(label[0] - line[0]) <= 2.0]
        if len(hits) != 1 or hits[0] in matched:
            return []
        matched.append(hits[0])
    return list(zip(matched, lines))


def _unit_text(text):
    return text.replace(' ', '') if compact(text) in {compact(u) for u in UNITS} else None


def _read_unit_columns(texts, owners, role, first):
    units = {}
    for c, kind in enumerate(role):
        if kind != 'unit':
            continue
        previous = None
        seen = set()
        for row in owners[first:]:
            cell = row[c]
            if cell in seen:
                continue
            seen.add(cell)
            if not texts[cell]:
                previous = None
            entries = []
            for y, raw, box in texts[cell]:
                if raw == '〃' and previous:
                    entries.append((y, previous[0], {'raw': raw, 'bbox': box, 'antecedent_bbox': previous[1]}))
                else:
                    unit = _unit_text(raw)
                    previous = (unit, box) if unit else None
                    entries.append((y, unit, {'raw': raw, 'bbox': box}))
            units[cell] = entries
    return units


def _value_unit(printed, header, unit_heading, percent, basis, output):
    # A dimension in a selector names the input column, not the labor/equipment quantity.
    if not output and unit_heading and SIZE_HEADER.search(compact(unit_heading)):
        header = None
    if output:
        return (header or percent), 'output_heading'
    if len(printed) > 1 or any(unit is None for unit, _ in printed):
        return None, 'ambiguous_printed_unit'
    row_unit = printed[0][0] if printed else None
    if len({compact(u) for u in (header, row_unit, percent) if u}) > 1:
        return None, 'unit_conflict'
    if row_unit:
        return row_unit, printed[0][1]
    if header or percent:
        return header or percent, 'column_heading' if header else 'printed_percent'
    return ('%', 'table_basis') if basis and '%' in basis else (None, 'unit_not_printed')


def extract_tables(doc, parts, code, doc_hash, meta_cache):
    """Yield (table_record, [evidence...], [table_text_notes...]) for tables inside the section."""
    tno = 0
    for pno, rect in parts:
        page = doc[pno - 1]
        remark_boxes = []
        for t in page.find_tables().tables:
            if not (t.bbox[1] >= rect.y0 - 1 and t.bbox[3] <= rect.y1 + 1):
                continue
            tno += 1
            rec = {'table_no': tno, 'pdf_page': pno, 'bbox': [round(v, 1) for v in t.bbox],
                   'status': 'complete', 'reasons': [], 'basis': None, 'title': None}
            # Caption (basis) and table title are the text lines just above the table.
            above = fitz.Rect(rect.x0, max(rect.y0, t.bbox[1] - 40), rect.x1, t.bbox[1] - 0.5)
            quantity_marks, ratio_titles = [], []
            for _, txt, bb in _lines(page, above) if above.height > 1 else []:
                if BASIS.match(txt.replace(' ', '')):
                    rec['basis'] = txt.replace(' ', '').strip('()')
                    rec['basis_mark'] = {'raw': txt, 'bbox': bb}
                elif (m := QUANTITY_DECLARATION.fullmatch(txt.replace(' ', ''))) and (u := _unit_text(m[2])):
                    if t.bbox[0]-2 <= bb[0] <= bb[2] <= t.bbox[2]+2 and 0 < t.bbox[1]-bb[3] <= 20:
                        quantity_marks.append((m[1], {'unit': u, 'kind': 'table_unit_declaration', 'raw': txt, 'bbox': bb}))
                elif re.match(r'^\d+\.\s*\S', txt):
                    rec['title'] = txt
                elif compact(txt).endswith('생산량비율(%)') and t.bbox[0] <= bb[0] <= bb[2] <= t.bbox[2] and 0 < t.bbox[1]-bb[3] <= 20:
                    ratio_titles.append({'unit': '%', 'kind': 'ratio_title', 'raw': txt, 'bbox': bb})
            try:
                owners, rects, nr, nc = _table_model(page, t)
            except ValueError as ex:
                rec['status'] = 'incomplete'
                rec['reasons'].append(str(ex))
                _audit_digits(page, rec, {}, {}, [])
                yield rec, [], []
                continue
            texts = {k: _lines(page, v) for k, v in rects.items()}
            labels = [compact(' '.join(ln[1] for ln in texts[row[0]])) for row in owners]
            remark = nc == 2 and nr == 1 and REMARK.fullmatch(labels[0])
            nested_rates = (labels == ['시공위치', '요율']
                            and any(b.contains(fitz.Rect(t.bbox)) for b in remark_boxes))
            if remark or nested_rates:
                if remark:
                    remark_boxes.append(fitz.Rect(t.bbox))
                body = ' / '.join(clean(' '.join(x[1] for x in texts[k])) for k in sorted(rects) if texts[k])
                rec['status'] = 'text_only'
                _audit_digits(page, rec, rects, dict.fromkeys(rects, 'printed_remark'), [])
                yield rec, [], [(t.bbox[1], body)]
                continue
            # Data rows start at the first row having a numeric cell beyond column 0.
            first = next((r for r in range(nr) if any(owners[r][c] == (r, c) and c > 0
                                                       and (_numeric_cell(texts[(r, c)]) or _mixed_cell(texts[(r, c)]))
                                                       for c in range(nc))), None)
            if first is None:
                reference_list = (nc == 2 and compact(' '.join(ln[1] for ln in texts[owners[0][0]])) == '항목'
                                  and texts[owners[0][1]]
                                  and all(OTHER_HEADING.match(ln[1]) for ln in texts[owners[0][1]])
                                  and all(compact(' '.join(ln[1] for ln in texts[row[0]])) in ('항목', '적용내용')
                                          for row in owners))
                if _numeric_words(page, rec['bbox']) and not reference_list:
                    rec['status'] = 'incomplete'
                    rec['reasons'].append('numeric lines with no identifiable data row')
                    _audit_digits(page, rec, rects, {}, [])
                    yield rec, [], []
                    continue
                # Text-only table (e.g. a code list attached to a note) -> note text, not cell evidence.
                body = ' / '.join(clean(' '.join(x[1] for x in texts[k])) for k in sorted(rects) if texts[k])
                rec['status'] = 'text_only'
                if reference_list:
                    _audit_digits(page, rec, rects, dict.fromkeys(rects, 'printed_reference_list'), [])
                yield rec, [], [(t.bbox[1], body)]
                continue
            header_rows = list(range(first))
            span = {}
            for r in header_rows:
                for j in range(nc):
                    span.setdefault(owners[r][j], set()).add(j)
            numeric_col = [any(owners[r][c] == (r, c) for r in range(first, nr))
                           and all(_numeric_cell(texts[(r, c)]) for r in range(first, nr) if owners[r][c] == (r, c))
                           for c in range(nc)]
            if numeric_col[0] and header_rows:
                top = span[owners[0][0]]
                if len(top) >= 2 and all(numeric_col[j] for j in top):
                    # Every column, the first included, is numeric under one group header: the row labels are in another
                    # table (a continuation block, e.g. 13-1-1). Rows cannot be identified here, so no value is kept.
                    rec['status'] = 'incomplete'
                    rec['reasons'].append('no row-label column (continuation of another table?)')
                    _audit_digits(page, rec, rects, {}, [])
                    yield rec, [], []
                    continue
            colpath, role, hdr_unit, unit_heading, header_marks = [], [], [], [], []
            for c in range(nc):
                path, label_path, marks, seen = [], [], [], set()
                for r in header_rows:
                    o = owners[r][c]
                    if o in seen:
                        continue
                    seen.add(o)
                    txt = clean(' '.join(x[1] for x in texts[o]))
                    if txt and (not path or path[-1] != txt):
                        path.append(txt)
                        marks.append({'raw': txt, 'bbox': rects[o], 'cell': o})
                        if not (len(span[o]) >= 2 and all(numeric_col[j] for j in span[o])):
                            label_path.append(txt)  # '배관 구분' over value columns names the group, not a label column
                colpath.append(path)
                header_marks.append(marks)
                joined = compact(' '.join(label_path))
                if c == 0 or LABEL_HDR.search(joined):
                    role.append('label')
                elif any(UNIT_HDR.match(compact(p)) for p in path):
                    role.append('unit')
                else:
                    role.append('value')
                u, unit_label = None, None
                for p in reversed(path):
                    m = PAREN_UNIT.search(p)
                    if m and (u := _unit_text(m.group(1).split(',')[-1])):
                        unit_label = p
                        break
                hdr_unit.append(u)
                unit_heading.append(unit_label)
            if not header_rows:
                rec['status'] = 'incomplete'
                rec['reasons'].append('no header rows')
            # Side-by-side halves ("좌우 2단", e.g. 4-1-6): a label column right after value columns, with values after it,
            # starts a new panel. Each value takes the row labels of its own panel only; panels must repeat the same
            # headers. Label columns after the last value column ('적용조건' in 1-4-4) describe the whole row (SHARED).
            last_value = max((c for c in range(nc) if role[c] == 'value'), default=-1)
            panel_of, k_ = [], 0
            for c in range(nc):
                if c > 0 and role[c] == 'label' and role[c - 1] == 'value' and c < last_value:
                    k_ += 1
                panel_of.append(SHARED if c > last_value and role[c] != 'value' else k_)
            npanels = k_ + 1
            if npanels > 1:
                heads = [[compact(x) for c in range(nc) if panel_of[c] == k for x in colpath[c]] for k in range(npanels)]
                rec['panels'] = npanels
                if any(h != heads[0] for h in heads[1:]):
                    rec['status'] = 'incomplete'
                    rec['reasons'].append('side-by-side halves have different headers')
            evid, notes, unlabeled_groups = [], [], set()
            classifications = {}
            for o, columns in span.items():
                # A merged numeric heading must sit above distinct printed workforce headings.
                group = len(columns) > 1 and all(
                    any(re.search(r'공\b|인부', ' '.join(x[1] for x in texts[owners[rr][j]]))
                        for rr in range(o[0]+1,first) if owners[rr][j] != o) for j in columns)
                if _header_label(texts[o], group):
                    classifications[o] = 'header_label'
            unit_lines = _read_unit_columns(texts, owners, role, first)
            non_numeric, held_scopes = [], []
            rowno = gno = 0
            for r in range(first, nr):
                cells = owners[r]
                tops = [c for c in range(nc) if cells[c] == (r, c)]
                if texts[cells[0]] and REMARK.fullmatch(compact(' '.join(ln[1] for ln in texts[cells[0]]))):
                    classifications.update({(r, c): 'printed_remark' for c in tops})
                    body = ' '.join(clean(' '.join(x[1] for x in texts[(r, c)])) for c in tops if texts[(r, c)])
                    notes.append((rects[(r, tops[0])][1], body))
                    continue
                for c in tops:
                    covered = [j for j in range(nc) if cells[j] == (r, c)]
                    if role[c] == 'label' and all(role[j] == 'label' for j in covered):
                        path = compact(' '.join(colpath[c]))
                        if SIZE_HEADER.search(path) or IDENTIFIER_HEADER.search(path) or not any(
                                value_of(line[1])[0] is not None for line in texts[(r, c)]):
                            classifications[(r, c)] = 'row_label'
                    if role[c] == 'unit' and all(role[j] == 'unit' for j in covered):
                        if not any(value_of(line[1])[0] is not None for line in texts[(r, c)]):
                            classifications[(r, c)] = 'unit_label'
                    if role[c] == 'value':
                        for _, txt, bb in texts[(r, c)] or [(None, '', rects[(r, c)])]:
                            state = ('blank' if not txt else 'dash' if txt in DASH else
                                     'unknown' if compact(txt) in UNKNOWN_VALUE else None)
                            if state:
                                non_numeric.append({'cell': [r, c], 'bbox': bb, 'raw': txt, 'category': state})
                            if state == 'unknown':
                                rec['status'] = 'incomplete'
                                rec['reasons'].append(f'row {r} column {c}: printed unresolved value')
                numeric_lines = {c: [ln for ln in texts[(r, c)] if value_of(ln[1])[0] is not None]
                                 for c in tops if role[c] == 'value'}
                numeric_lines = {c: ls for c, ls in numeric_lines.items() if ls}
                vcols = [c for c in numeric_lines if _numeric_cell(texts[(r, c)]) or _mixed_cell(texts[(r, c)])]
                if not vcols:
                    if numeric_lines:
                        rec['status'] = 'incomplete'
                        rec['reasons'].extend(f'row {r} column {c}: numeric lines without cell evidence'
                                              for c in numeric_lines)
                        continue
                    body = ' '.join(clean(' '.join(x[1] for x in texts[(r, c)])) for c in tops if texts[(r, c)])
                    if body:
                        notes.append((rects[(r, tops[0])][1], body))  # remark row such as '비 고 - …'
                    continue
                counts = {c: len(texts[cells[c]]) for c in range(nc)}
                label_cols = [c for c in range(nc) if role[c] == 'label']
                anchor_col = max(label_cols, key=lambda c: (counts[c], -c)) if label_cols else None
                L = counts[anchor_col] if anchor_col is not None else 1
                vmax = max(counts[c] for c in vcols)
                if L > 1 and vmax == 1:
                    L = 1  # wrapped label text, single logical row
                if vmax > max(L, 1):
                    rec['status'] = 'incomplete'
                    rec['reasons'].append(f'row {r}: more value lines than labels')
                anchors = [y for y, _, _ in texts[cells[anchor_col]]] if L > 1 else []
                spacing = min((b - a for a, b in zip(anchors, anchors[1:])), default=0)

                def align(c):
                    """[(anchor index or None for row-group level, line)]."""
                    ls = texts[cells[c]]
                    if L == 1:
                        if role[c] == 'value':
                            return [(0, ls[0])] if ls else []
                        return [(0, (ls[0][0], squash([x[1] for x in ls]), ls[0][2]))] if ls else []
                    if len(ls) == L and role[c] != 'value':
                        if c != anchor_col and any(abs(line[0] - y) > 2.0 for line, y in zip(ls, anchors)):
                            rec['status'] = 'incomplete'
                            rec['reasons'].append(f'row {r} column {c}: secondary row labels do not align')
                        return list(enumerate(ls))
                    if len(ls) == 1:
                        return [(None, ls[0])]
                    own = [x for x in label_cols if panel_of[x] == panel_of[c]]
                    pa = max(own, key=lambda x: (counts[x], -x)) if own else None  # row-label column of this panel
                    if role[c] == 'label' and pa is not None and c < pa and 1 < len(ls) < counts[pa]:
                        # Fewer lines than rows in an outer label column: a wrapped group label (13-1-1 '압력배관용 /
                        # 탄소강관 / KSD3562 / SCH#40') or labels of a different side table (5-1-2) or partial codes.
                        # Not guessed: lines are aligned as before and the table needs a person's check.
                        rec['status'] = 'incomplete'
                        rec['reasons'].append(f'row {r} column {c}: {len(ls)} label lines for {counts[pa]} rows')
                    out, bad = [], False
                    for ln in ls:
                        k = min(range(L), key=lambda i: abs(anchors[i] - ln[0]))
                        bad = bad or abs(anchors[k] - ln[0]) > max(spacing * 0.45, 2.0)
                        out.append((k, ln))
                    bad = bad or len({k for k, _ in out}) != len(out)
                    if bad and role[c] != 'value':
                        return [(None, (ls[0][0], ' '.join(x[1] for x in ls), ls[0][2]))]  # wrapped group label
                    if bad:
                        rec['status'] = 'incomplete'
                        rec['reasons'].append(f'row {r} column {c}: value lines do not align with row labels')
                    return out

                group_by = {p_: [] for p_ in list(range(npanels)) + [SHARED]}
                anchor_by = {p_: {i: [] for i in range(L)} for p_ in list(range(npanels)) + [SHARED]}
                for c in range(nc):
                    if role[c] != 'label':
                        continue
                    group_labels, per_anchor = group_by[panel_of[c]], anchor_by[panel_of[c]]
                    for k, (_, txt, _) in align(c):
                        if k is None:
                            if not group_labels or group_labels[-1] != txt:
                                group_labels.append(txt)
                        elif not per_anchor[k] or per_anchor[k][-1] != txt:
                            per_anchor[k].append(txt)
                base_row = rowno
                rowno += L
                group_id = None
                emitted = set()
                for c in vcols:
                    own, sh = panel_of[c], SHARED
                    scope = [j for j in range(nc) if cells[j] == (r, c)]
                    end = r + 1
                    while end < nr and owners[end][c] == (r, c):
                        end += 1
                    physical_rows = list(range(r + 1, end + 1))
                    output = (any(OUTPUT_HEADER.search(compact(h)) for h in colpath[c])
                              or rec['basis'] == '일당' and compact(unit_heading[c]).startswith('수량(')
                              and compact(hdr_unit[c]) in ('m','m2','m3','kg') and len(colpath[c]) > 1)
                    if len(scope) > 1 and not (
                        output and len(texts[(r, c)]) == 1 and colpath[c][:-1]
                        and all(role[j] == 'value' and panel_of[j] == own and hdr_unit[j] == hdr_unit[c]
                                and colpath[j][:-1] == colpath[c][:-1] for j in scope)
                    ):
                        held_scopes.append({'grid_cell': [r, c], 'bbox': rects[(r, c)], 'physical_rows': physical_rows,
                                            'columns': [f'c{j+1}' for j in scope], 'headers': [colpath[j] for j in scope],
                                            'raw': [line[1] for line in texts[(r, c)]]})
                        rec['reasons'].append(f'row {r} column {c}: value spans several columns')
                        continue
                    group_labels = group_by[own] + group_by[sh]
                    per_anchor = {i: anchor_by[own][i] + anchor_by[sh][i] for i in range(L)}
                    mixed = not _numeric_cell(texts[(r, c)])
                    if mixed:
                        # Equal line counts alone do not establish the row association.
                        own_labels = [j for j in label_cols if panel_of[j] == own and counts[j] == L and j < c]
                        same_row = next((texts[cells[j]] for j in own_labels
                                         if len({compact(ln[1]) for ln in texts[cells[j]]}) == L
                                         and all(abs(ln[0] - y) <= 2.0 and ln[1] not in DASH
                                                for ln, y in zip(texts[cells[j]], anchors))), [])
                        assigned = (_coordinate_alignment(texts[(r, c)], same_row)
                                    if L > 1 and colpath[c] and cells.count((r, c)) == 1 else [])
                    else:
                        if L > 1 and len(texts[(r, c)]) > 1:
                            own_labels = [j for j in label_cols if panel_of[j] == own and counts[j] == L and j < c]
                            # Prefer the label nearest the values, rather than a peer panel's labels.
                            assigned = _coordinate_alignment(texts[(r, c)], texts[cells[own_labels[-1]]]) if own_labels else []
                        else:
                            assigned = align(c)
                    for k, (y, txt, bb) in assigned:
                        val, pct = value_of(txt)
                        if val is None:  # printed dash, not a zero or a missing line
                            continue
                        if k is None:
                            if group_id is None:
                                gno += 1
                                group_id = f'g{gno}'
                            rid, rpath = group_id, [label for label in group_labels if label not in DASH]
                        else:
                            rid = f'r{base_row + k + 1}'
                            rpath = list(group_labels) + per_anchor.get(k, [])
                        printed = []
                        for j in range(nc):
                            if role[j] != 'unit' or panel_of[j] not in (own, sh):
                                continue
                            entries = unit_lines.get(cells[j], [])
                            aligned = [(u, source) for uy, u, source in entries if abs(uy - y) <= 2.0]
                            if not aligned and len(entries) == 1 and (L == 1 or cells[j][0] < r or k is None):
                                aligned = [entries[0][1:]]
                            printed.extend(x for x in aligned if x not in printed)
                        unit, unit_source = _value_unit(printed, hdr_unit[c], unit_heading[c], pct, rec['basis'], output)
                        quantity_kind = ('work_output' if output else
                                         'equipment_coefficient' if any(COEFFICIENT_HEADER.search(compact(h)) for h in colpath[c]) else
                                         'equipment_service_time' if any(SERVICE_TIME_HEADER.search(compact(h)) for h in colpath[c]) else
                                         'quantity')
                        options = [{'unit': u, 'kind': 'row_unit', **src} for u, src in printed]
                        if hdr_unit[c]:
                            kind = ('selector' if not output and SIZE_HEADER.search(compact(unit_heading[c])) else
                                    'output_unit' if output else 'column_unit')
                            options.extend({'unit': hdr_unit[c], 'kind': kind, **mark} for mark in header_marks[c]
                                           if mark['raw'] == unit_heading[c])
                        if pct:
                            options.append({'unit': pct, 'kind': 'value_percent', 'raw': txt, 'bbox': bb})
                        if 'basis_mark' in rec:
                            options.append({'unit': None, 'kind': 'table_basis', **rec['basis_mark']})
                        if role.count('value') == 1:
                            options.extend(mark for heading, mark in quantity_marks if any(compact(h)==heading for h in colpath[c]))
                        options.extend(ratio_titles)
                        for mark in header_marks[c]:
                            if COEFFICIENT_HEADER.search(compact(mark['raw'])) or SERVICE_TIME_HEADER.search(compact(mark['raw'])):
                                options.append({'unit': None, 'kind': quantity_kind, **mark})
                        if quantity_kind in ('equipment_coefficient', 'equipment_service_time'):
                            unit, unit_source = None, quantity_kind
                        if mixed and not rpath:
                            continue
                        if not rpath and k is not None:
                            rec['status'] = 'incomplete'
                            rec['reasons'].append(f'{rid} c{c + 1}: value without a row label')
                        elif not rpath:
                            unlabeled_groups.add(rid)
                        # The common daily output is printed across exactly the same crew rows as its phase label.
                        shared_phase_output = (output and k is None and rec['basis']=='일당' and end > r + 1
                                               and any(panel_of[j] == own and cells[j] == (r,j)
                                                       and compact(' '.join(ln[1] for ln in texts[(r,j)])) in ('설치','해체','철거')
                                                       and all(owners[i][j] == (r,j) for i in range(r,end))
                                                       and (end == nr or owners[end][j] != (r,j)) for j in label_cols))
                        evid.append({'evidence_id': f'{code}:t{tno}:{rid}:c{c + 1}', 'kind': 'cell',
                                     'table_no': tno, 'pdf_page': pno, 'row_id': rid, 'row_path': rpath,
                                     'col_id': f'c{c + 1}', 'col_path': colpath[c][:-1] if len(scope) > 1 else colpath[c], 'unit': unit,
                                     'unit_basis': rec['basis'], 'value': val, 'raw': txt, 'bbox': bb,
                                     'grid_cell': (r, c), 'grid_bbox': rects[(r, c)],
                                     'physical_rows': physical_rows, 'column_scope': [f'c{j + 1}' for j in scope], 'unit_source': unit_source,
                                     'unit_candidates': options, 'quantity_kind': quantity_kind,
                                     'calculation_status': ('scope_review' if len(scope) > 1 or len(physical_rows) > 1 and not shared_phase_output else
                                                            'unit_review' if unit is None else 'ready')})
                        if shared_phase_output:
                            evid[-1]['row_scope_source'] = 'matching_printed_phase'
                        if len(scope) > 1:
                            evid[-1]['column_scope_paths'] = [colpath[j] for j in scope]
                        emitted.add((c, tuple(bb)))
                for c, lines in numeric_lines.items():
                    missing = sum((c, tuple(bb)) not in emitted for _, _, bb in lines)
                    if missing:
                        rec['status'] = 'incomplete'
                        rec['reasons'].append(f'row {r} column {c}: {missing} numeric line(s) without cell evidence')
            if len(unlabeled_groups) > 1:  # one unlabeled group is the whole table; two cannot be told apart
                rec['status'] = 'incomplete'
                rec['reasons'].append(f'{len(unlabeled_groups)} row groups without labels')
            if npanels > 1:
                rec['panel_of'] = {f'c{c + 1}': (panel_of[c] + 1 if panel_of[c] != SHARED else 'shared') for c in range(nc)}
            rec['header_paths'] = {f'c{c + 1}': colpath[c] for c in range(nc)}
            rec['roles'] = {f'c{c + 1}': role[c] for c in range(nc)}
            rec['n_values'] = len(evid)
            if not evid:
                rec['status'] = 'incomplete'
                rec['reasons'].append('no values extracted')
            _audit_digits(page, rec, rects, classifications, evid)
            if non_numeric:
                rec['non_numeric_regions'] = non_numeric
            if held_scopes:
                rec['held_column_scopes'] = held_scopes
            rec['calculation_status'] = ('structure_review' if rec['status'] != 'complete' else
                                         'cell_review' if any(e['calculation_status'] != 'ready' for e in evid) else 'ready')
            for e in evid:
                e['table_status'] = rec['status']
            yield rec, evid, notes


# ---------------------------------------------------------------- notes

def extract_notes(doc, parts, tables, title):
    """Paragraphs and numbered notes outside tables, in reading order, plus remark rows and text tables."""
    items = []
    tbl = {}
    for rec in tables:
        tbl.setdefault(rec['pdf_page'], []).append(fitz.Rect(rec['bbox']))
    title_c = compact(title)
    cur = None
    last_y = None
    for pno, rect in parts:
        page = doc[pno - 1]
        lines = []
        for b in page.get_text('dict', clip=rect)['blocks']:
            for l in b.get('lines', []):
                t = ''.join(s['text'] for s in l['spans']).strip()
                if not t:
                    continue
                bb = fitz.Rect(l['bbox'])
                center = fitz.Point((bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2)
                if any(r.contains(center) for r in tbl.get(pno, [])):
                    continue
                if is_footer(page, l['bbox'], t):
                    continue
                lines.append((round((bb.y0 + bb.y1) / 2, 1), bb.x0, t, l['bbox']))
        lines.sort()
        merged = []
        for y, x, t, bb in lines:
            if merged and abs(merged[-1][0] - y) <= 2.0:
                merged[-1][1].append((x, t))
            else:
                merged.append([y, [(x, t)], bb])
        for y, parts_, bb in merged:
            text = squash([t for _, t in sorted(parts_)])
            ctext = compact(text)
            if ctext and (ctext == title_c or (len(ctext) >= 6 and title_c.startswith(ctext))):
                continue  # section heading line
            if OTHER_HEADING.match(text) and len(text) < 60:
                continue  # next chapter/section heading inside the bounds
            if re.fullmatch(r'[\d\s]+', text):
                continue  # stray page numbers on rotated pages
            if BASIS.match(text.replace(' ', '')) or (re.match(r'^\d+\.\s*\S', text) and len(text) < 40):
                continue  # caption or table title, kept with the table
            starts = text[:1] in CIRCLED or text.startswith('[주]') or text.startswith('- ') or text.startswith('비 고') \
                or re.match(r'^단,', text) or REFERENCE.match(text)
            if cur is None or starts or (pno == cur['pdf_page'] and last_y is not None and y - last_y > 22):
                cur = {'pdf_page': pno, 'y': y, 'text': text, 'bbox': [round(v, 1) for v in bb]}
                items.append(cur)
            else:
                cur['text'] += ' ' + text
            last_y = y
    return items


# ---------------------------------------------------------------- section build

def build_section(doc, index_db, doc_hash, page, code):
    title, parts = section_bounds(doc, index_db, page, code)
    metas = {pno: page_meta(doc, pno) for pno, _ in parts}
    tables, evid, row_notes = [], [], []
    for rec, ev, notes in extract_tables(doc, parts, code, doc_hash, metas):
        tables.append(rec)
        evid.extend(ev)
        row_notes.extend((rec['pdf_page'], y, body, rec['status']) for y, body in notes)
    notes = extract_notes(doc, parts, tables, title)
    # Remark rows and text-only tables are notes too; a code list right after a '다음 항목' note joins it.
    for pno, y, body, status in row_notes:
        before = [n for n in notes if (n['pdf_page'], n['y']) < (pno, y)]
        prev = max(before, key=lambda n: (n['pdf_page'], n['y'])) if before else None
        if status == 'text_only' and prev is not None and '다음 항목' in prev['text']:
            prev['text'] += ' [목록] ' + body
        else:
            notes.append({'pdf_page': pno, 'y': y, 'text': body, 'bbox': None})
    notes.sort(key=lambda n: (n['pdf_page'], n['y']))
    note_ev = []
    for i, n in enumerate(notes, 1):
        note_ev.append({'evidence_id': f'{code}:n{i}', 'kind': 'note', 'pdf_page': n['pdf_page'],
                        'text': ' '.join(n['text'].split()), 'bbox': n['bbox'], 'table_no': None,
                        'row_id': None, 'row_path': None, 'col_id': None, 'col_path': None,
                        'unit': None, 'unit_basis': None, 'value': None, 'raw': None, 'table_status': None})
    for e in evid + note_ev:
        m = metas[e['pdf_page']]
        e.update(document_hash=doc_hash, code=code, title=title, start_page=page,
                 printed_page=m['printed_page'], division=m['division'], chapter=m['chapter'])
    sec = {'document_hash': doc_hash, 'code': code, 'title': title, 'start_page': page,
           'pages': [p for p, _ in parts], 'meta': metas, 'tables': tables, 'extractor': EXTRACTOR_VERSION}
    blob = json.dumps({'s': sec, 'e': evid + note_ev}, ensure_ascii=False, sort_keys=True)
    sec['excerpt_sha256'] = hashlib.sha256(blob.encode('utf-8')).hexdigest()
    return sec, evid + note_ev
