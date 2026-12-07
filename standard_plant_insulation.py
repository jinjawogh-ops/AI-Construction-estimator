"""TASK-011C: 기계설비 13-3-1 pipe보온 (PDF 813-819) as three reviewed rules.

* `pipe`  : 관(m당) 보온공·특별인부 for thickness <= 90 mm, from the five thickness tables (813-817), with the net
            straight-pipe material quantities of the same row (성형물·철선·Lagging Sheet·Screw, [주]① 정미 수량).
* `parts` : Fitting·Hanger·Valve및Flange(개당) for thickness <= 90 mm ([주]② cut and shaped insulation).
* `pipe_91`: 관(m당) for thickness >= 91 mm by [주]⑨: 보온공 = (12,000 / X^K + 200) x V / C, 특별인부 = 보온공 x 1.5,
            V = pi/4 (d1^2 - d0^2) per metre. The quantity is the reviewed insulation volume (sum of V x length) from the
            dimension rows with the actual pipe OD and one thickness X, so the per-cubic-metre factor is (12,000/X^K+200)/C.
            12,000 and 200 are printed in a private-use font; they are bound to that exact glyph sequence (verified
            against the page image) and registration stops if the sequence differs. C and K come from the constant table.

Held: multi-layer insulation ([주]④ adds each layer, the remark adds 50% to the full thickness — they differ), cold
insulation ([주]⑦ discretionary), other than the basic specification ([주]⑧), parts above 90 mm ([주]⑨ '적의 적용').
"""
from __future__ import annotations

import re
from decimal import Decimal as D

from ai_assist.evidence import compact

BANDS = {1: ('30㎜이하', '0', '30', '보온두께30mm이하'), 2: ('40㎜이하', '30', '40', '보온두께31mm∼40mm'), 3: ('60㎜이하', '40', '60', '보온두께41mm∼60mm'),
         4: ('75㎜이하', '60', '75', '보온두께61mm∼75mm'), 5: ('90㎜이하', '75', '90', '보온두께76mm∼90mm')}
PARTS = ('Fitting(개당)', 'Hanger(개당)', 'Valve및Flange(개당)')
ROLES = ('보온공', '특별인부')
MATERIALS = ('성형물(m)', '철선(m)', 'Lagging Sheet(㎡)', 'Sheet Metal Screw(개)')
# '(12,000' / 'X^K' / '+200)×' printed with a private-use font: E034='1', E035='2', E052=',', E03D='0', E048='+', E045=')'
FORMULA_GLYPHS = '×'
NOTES = [('Prefabricated Sheet로 Lagging', 'remark'), ('① 본 품은 플랜트 배관보온', 'scope'), ('② 엘보, 밸브 등은', 'parts'),
         ('③ 본 품은 보온재 소운반', 'includes'), ('2매이상 겹쳐 보온하는 경우는 각각의 품을 합산', 'layers'), ('Lagging Sheet 물량을 3', 'sheet'),
         ('철선은 Pipe길이 1m에 5회', 'wire'), ('Cold 보온시공', 'cold'), ('보온 기본사양', 'basic'), ('두께 91㎜이상 보온은', 'formula'),
         ('<구경별상수>', 'constants')]


def _size(label):
    return re.sub(r'[øφ\s]', '', label)


def rule_payload(doc, con, sec, ev, spec, digest):
    from standard_rules import EXTRACTOR_VERSION, SPEC_VERSION, plain, require, sha
    kind = spec.get('plant_insulation')
    require(set(spec) == {'spec', 'division', 'code', 'page', 'calculation_type', 'phase', 'plant_insulation'} and spec['spec'] == SPEC_VERSION
            and kind in ('pipe', 'parts', 'pipe_91') and spec['code'] == '13-3-1' and spec['page'] == 813 and spec['division'] == '기계설비'
            and spec['calculation_type'] == 'per_unit' and spec['phase'] == 'install', '13-3-1 보온 규칙은 PDF 813쪽 설치 단위당 품으로만 지정합니다.')
    tables = {t['table_no']: t for t in sec['tables']}
    cells = [e for e in ev if e['kind'] == 'cell']
    by_id = {e['evidence_id']: e for e in ev}
    notes = {e['evidence_id']: e for e in ev if e['kind'] == 'note'}
    role = {}
    for nid, e in notes.items():
        hit = [r for p, r in NOTES if p in e['text']]
        require(len(hit) == 1, f'{nid} 원문 주석을 처리 규칙 하나로 식별할 수 없습니다: {e["text"][:40]}')
        role[nid] = hit[0]
    by = {r: sorted((n for n, x in role.items() if x == r), key=lambda n: int(n.split(':n')[1])) for _, r in NOTES}
    require(all(len(v) == (5 if r == 'remark' else 1) for r, v in by.items()), '13-3-1 원문 주석 구성이 검토한 원문과 다릅니다.')
    remarks = {notes[n]['text'] for n in by['remark']}
    require(len(remarks) == 1, '다섯 표의 비고가 서로 다릅니다.')
    remark = remarks.pop()
    prefab, raw = re.search(r'Prefabricated Sheet로 Lagging할 때는 본 품에 (\d+)%를 가산', remark), re.search(r'원자재 \(Rawmaterial\)로 시공할 때는 본 품에 (\d+)%를 가산', remark)
    require(prefab and raw, '비고의 Lagging 가산율을 읽지 못했습니다.')

    # ---- the five thickness tables: same 17 sizes, verified titles and column headers
    rows = {}
    for no, (label, lo, hi, title) in BANDS.items():
        t = tables.get(no)
        require(t and t['status'] == 'complete' and t['pdf_page'] == 812 + no, f'{title} 표를 완전한 표로 확인하지 못했습니다.')
        x0, y0, x1, _ = t['bbox']
        above = doc[t['pdf_page'] - 1].get_text('text', clip=(x0, y0 - 40, x1, y0))
        require(compact(title) in compact(above), f'표 {no}의 제목이 {title}이 아닙니다.')
        for c in (c for c in cells if c['table_no'] == no):
            require(c['row_path'] and len(c['col_path'] or []) == 2, f'{c["evidence_id"]} 행·열을 확인할 수 없습니다.')
            rows.setdefault(label, {}).setdefault(_size(c['row_path'][-1]), {})[tuple(compact(x) for x in c['col_path'])] = c
    sizes = list(rows[BANDS[1][0]])
    want = {(compact(p), compact(r)) for p in ('관(m당)',) + PARTS for r in ROLES} | {(compact('직관의물량'), compact(m)) for m in MATERIALS}
    for label, by_size in rows.items():
        require(list(by_size) == sizes and len(sizes) == 17, f'{label} 표의 구경 행이 다른 표와 다릅니다.')
        for s, cols in by_size.items():
            require(set(cols) == want, f'{label} {s} 행의 열 구성이 원문 머리글과 다릅니다.')
            require(all(re.fullmatch(r'\d+(?:\.\d+)?', c['value'] or '') for c in cols.values()), f'{label} {s} 행에 숫자가 아닌 값이 있습니다.')

    def res(c, name):
        return {'name': name, 'kind': 'labor', 'unit': '인·일', 'factor': c['value'], 'cell': c['evidence_id']}
    lines, used = [], set()
    band_sel = {'key': 'thickness_mm', 'label': '보온 두께(mm, 원문 두께 구간)', 'kind': 'upto', 'values': [b[0] for b in BANDS.values()],
                'bounds': {b[0]: [b[1], b[2]] for b in BANDS.values()}}
    if kind in ('pipe', 'parts'):
        for label in band_sel['values']:
            for s in sizes:
                cols = rows[label][s]
                for part in (('관(m당)',) if kind == 'pipe' else PARTS):
                    rr = [res(cols[(compact(part), compact(r))], r) for r in ROLES]
                    line = {'phase': 'install', 'select': {'size_mm': s, 'thickness_mm': label} if kind == 'pipe' else {'part': part, 'size_mm': s, 'thickness_mm': label},
                            'resources': rr}
                    used |= {r['cell'] for r in rr}
                    if kind == 'pipe':
                        mats = [cols[(compact('직관의물량'), compact(m))] for m in MATERIALS]
                        line['materials'] = [{'name': m, 'per_quantity': c['value'], 'cell': c['evidence_id']} for m, c in zip(MATERIALS, mats)]
                        used |= {c['evidence_id'] for c in mats}
                    lines.append(line)
        selectors = ([] if kind == 'pipe' else [{'key': 'part', 'label': '부속 구분 ([주]② 절단 가공 보온)', 'kind': 'choice', 'values': list(PARTS)}]) + \
                    [{'key': 'size_mm', 'label': '배관 구경(mm, 원문 행)', 'kind': 'size', 'values': sizes}, band_sel]
        quantity = {'unit': 'm' if kind == 'pipe' else '개', 'base_quantity': '1'}
    else:
        # ---- [주]⑨ constants: C per row, K merged over contiguous rows (matched by the merged cell's vertical span)
        consts = [c for c in cells if c['table_no'] in (6, 7)]
        cs = {(c['table_no'], c['row_path'][-1]): c for c in consts if c['col_path'] == ['C'] and c['row_path']}
        ks = [c for c in consts if c['col_path'] == ['K']]
        k_of = {}  # a K value spans the grid row between two horizontal rules; every C row inside that span takes it
        for tno in (6, 7):
            t = tables[tno]
            grid = [g for g in doc[t['pdf_page'] - 1].find_tables().tables if all(abs(a - b) < 0.5 for a, b in zip(g.bbox, t['bbox']))]
            require(len(grid) == 1 and grid[0].col_count == 3, '구경별 상수표 격자를 하나로 찾지 못했습니다.')
            for row in grid[0].rows[1:]:
                y0, y1 = row.cells[2][1], row.cells[2][3]
                inside = lambda c: y0 <= (c['bbox'][1] + c['bbox'][3]) / 2 <= y1  # noqa: E731
                kk = [k for k in ks if k['table_no'] == tno and inside(k)]
                require(len(kk) == 1, '구경별 상수표의 K 묶음을 하나로 확인할 수 없습니다.')
                for (tn, size), c in cs.items():
                    if tn == tno and inside(c):
                        require(size not in k_of, f'{size} 행이 두 K 묶음에 걸칩니다.')
                        k_of[size] = kk[0]
        require(set(k_of) == {size for _, size in cs}, '모든 구경 행의 K 상수를 대응하지 못했습니다.')
        require(len(cs) == 17 and {c['evidence_id'] for c in k_of.values()} == {k['evidence_id'] for k in ks}
                and all(re.fullmatch(r'\d+', c['value']) for c in cs.values()) and all(re.fullmatch(r'\d+\.\d+', k['value']) for k in ks),
                '구경별 상수표의 C·K 값을 모두 확인하지 못했습니다.')
        fnote = notes[by['formula'][0]]
        words = [w[4] for w in doc[fnote['pdf_page'] - 1].get_text('words')]
        mult = re.search(r'특별인부 품 = 보온공 품×(\d+(?:\.\d+)?)', ' '.join(fnote['text'].split()))
        require(FORMULA_GLYPHS in words and mult and '보온두께' in fnote['text'] and '보온부피' in fnote['text'],
                '[주]⑨ 공식의 원문 글리프(12,000·200) 또는 특별인부 배수를 확인할 수 없습니다. 등록 보류.')
        for (tno, size), c in cs.items():
            k = k_of[size]
            s = _size(size)
            rr = [{'name': '보온공', 'kind': 'labor', 'unit': '인·일', 'factor': None, 'cell': c['evidence_id'],
                   'formula': {'kind': '13-3-1-9', 'numerator': '12000', 'addend': '200', 'C': c['value'], 'K': k['value'], 'k_cell': k['evidence_id'], 'multiplier': '1'}},
                  {'name': '특별인부', 'kind': 'labor', 'unit': '인·일', 'factor': None, 'cell': c['evidence_id'],
                   'formula': {'kind': '13-3-1-9', 'numerator': '12000', 'addend': '200', 'C': c['value'], 'K': k['value'], 'k_cell': k['evidence_id'], 'multiplier': mult.group(1)}}]
            lines.append({'phase': 'install', 'select': {'size_mm': s}, 'resources': rr})
            used |= {c['evidence_id'], k['evidence_id']}
        selectors = [{'key': 'size_mm', 'label': '배관 구경(mm, 구경별 상수표 행)', 'kind': 'size', 'values': [l['select']['size_mm'] for l in lines]}]
        quantity = {'unit': '㎥', 'base_quantity': '1'}
    conditions = [
        {'key': 'target_confirm', 'label': '플랜트 배관을 성형 보온재로 보온하는 작업입니까? ([주]①)', 'options': ['해당', '해당 아님'], 'required': '해당', 'evidence_ids': by['scope']},
        {'key': 'basic_spec', 'label': '보온 기본사양(Pipe+성형보온재+철선+PIECE연결)입니까? (이외 사양은 [주]⑧ 별도 계산)', 'options': ['기본사양', '다른 사양 또는 확인 필요'],
         'required': '기본사양', 'evidence_ids': by['basic']},
        {'key': 'single_layer', 'label': '1매(한 겹) 보온입니까? (2매 이상은 [주]④ 각각 합산과 비고의 50% 가산이 달라 계산 보류)', 'options': ['1매', '2매 이상 또는 확인 필요'],
         'required': '1매', 'evidence_ids': by['layers'] + by['remark'][:1]},
        {'key': 'hot', 'label': 'Hot 보온입니까? (Cold 보온의 적량 할증은 [주]⑦ 재량이라 계산 보류)', 'options': ['Hot 보온', 'Cold 보온 또는 확인 필요'],
         'required': 'Hot 보온', 'evidence_ids': by['cold']},
    ]
    rid = by['remark'][0]
    adjustments = [
        {'key': 'prefab_lagging', 'label': f'Prefabricated Sheet로 Lagging합니까? (본 품 {prefab.group(1)}% 가산)', 'options': ['해당', '해당 없음'], 'when': '해당',
         'type': 'labor_surcharge', 'percent': prefab.group(1), 'conflicts': ['raw_lagging'], 'note_id': rid, 'evidence': remark},
        {'key': 'raw_lagging', 'label': f'컬러강판·아연도강판·스테인리스·알루미늄판 등 원자재로 Lagging합니까? (본 품 {raw.group(1)}% 가산)', 'options': ['해당', '해당 없음'],
         'when': '해당', 'type': 'labor_surcharge', 'percent': raw.group(1), 'conflicts': ['prefab_lagging'], 'note_id': rid, 'evidence': remark},
    ]
    evidence = {i: {'kind': 'cell', 'pdf_page': by_id[i]['pdf_page'], 'value': by_id[i]['value'], 'unit': by_id[i]['unit'],
                    'row_path': by_id[i]['row_path'], 'col_path': by_id[i]['col_path']} for i in used}
    evidence.update({nid: {'kind': 'note', 'pdf_page': e['pdf_page'], 'text': e['text']} for nid, e in notes.items()})
    name = {'pipe': '관(m당)', 'parts': 'Fitting·Hanger·Valve및Flange(개당)', 'pipe_91': '관 91㎜ 이상([주]⑨ 공식)'}[kind]
    info = {n: r for n, r in role.items() if r in ('parts', 'sheet', 'wire', 'constants', 'formula')}
    return {'schema': 'rule-payload-v1', 'rule_key': f'기계설비:13-3-1:{kind}', 'document_hash': digest, 'extractor': EXTRACTOR_VERSION,
            'excerpt_sha256': sec['excerpt_sha256'], 'spec_sha256': sha(spec), 'division': ev[0]['division'], 'chapter': ev[0]['chapter'],
            'code': '13-3-1', 'page': 813, 'title': f"{sec['title']} · {name}", 'pages': sorted({e['pdf_page'] for e in evidence.values()}),
            'calculation_type': 'per_unit', 'phases': ['install'], 'quantity': quantity, 'volume_quantity': kind == 'pipe_91',
            'selectors': selectors, 'unavailable': [], 'conditions': conditions, 'lines': lines, 'adjustments': adjustments, 'expenses': [],
            'includes': [{'note_id': n, 'text': notes[n]['text']} for n in by['includes'] + by['parts']], 'separate_review': [],
            'dispositions': {n: {'remark': 'labor_surcharge', 'scope': 'applicability', 'basic': 'applicability', 'layers': 'applicability',
                                 'cold': 'applicability', 'includes': 'includes', 'parts': 'includes'}.get(r, 'info') for n, r in role.items()},
            'info_reasons': {n: {'sheet': "Lagging Sheet 3'×6' 1매 = 1.35㎡ 환산(자재 참고)", 'wire': '철선은 관 1m에 5회(직관 물량에 반영)',
                                 'constants': '91㎜ 이상 공식의 구경별 상수', 'formula': '91㎜ 이상 관(m당) 공식(pipe_91 규칙)',
                                 'parts': '엘보·밸브 등 절단 가공 보온(부속 규칙)'}[r] for n, r in info.items()},
            'unused_tables': {}, 'base_rule': None, 'evidence': evidence}
