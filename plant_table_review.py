"""Human-reviewed evidence mapping for the registered 13-1-1 SCH#40 continuation."""
import json
import re
from datetime import datetime
from itertools import zip_longest

from ai_assist.evidence import _lines, compact
from standard_rules import PDF_HASH, open_registered, require, sha

VERSION = 'plant-sch40-continuation-v1'
CODE = '13-1-1'
SCHEMA = """
CREATE TABLE IF NOT EXISTS plant_table_reviews (
    review_id INTEGER PRIMARY KEY, document_hash TEXT NOT NULL, version TEXT NOT NULL,
    mapping_sha256 TEXT NOT NULL UNIQUE, payload_json TEXT NOT NULL,
    reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS plant_table_reviews_no_update BEFORE UPDATE ON plant_table_reviews
BEGIN SELECT RAISE(ABORT, 'plant table reviews are immutable'); END;
CREATE TRIGGER IF NOT EXISTS plant_table_reviews_no_delete BEFORE DELETE ON plant_table_reviews
BEGIN SELECT RAISE(ABORT, 'plant table reviews are immutable'); END;
"""

ANCHOR = ['구분', '규격', '외경', '두께', '단위중량', '배관구분', '', '', '']
CONTINUED = ['배관구분'] + [''] * 9
ROLES = ['플랜트용접공', '특별인부', '', '플랜트용접공', '플랜트배관공', '특별인부',
         '플랜트배관공', '플랜트용접공', '특별인부', '']


def grid_at(page, header):
    hits = [grid for grid in page.find_tables() if grid.row_count == 5 and grid.col_count == len(header)
            and [compact(x) for x in grid.extract()[0]] == header]
    require(len(hits) == 1, '원문 표의 병합 머리글이 다르거나 표를 하나로 찾을 수 없습니다.')
    return hits[0]


def column_lines(page, grid, columns):
    rects = grid.rows[4].cells
    require(all(rects[i] for i in columns), '원문의 값 열 위치를 확인할 수 없습니다.')
    values = [_lines(page, rects[i]) for i in columns]
    require(values[0] and all(len(v) == len(values[0]) for v in values), '병합 표 내부의 값 행 개수가 다릅니다.')
    for row in zip(*values):
        require(all(abs(item[0] - row[0][0]) <= 3 for item in row), '같은 표의 값들이 수평으로 대응하지 않습니다.')
        require(all(re.fullmatch(r'\d+(?:\.\d+)?', item[1]) for item in row), '원문에 숫자로 식별할 수 없는 값이 있습니다.')
    return list(zip(*values))


def continuation(doc, n):
    page = doc[n - 1]
    grid = grid_at(page, CONTINUED)
    raw = grid.extract()
    require(compact(raw[1][0]) == '옥내배관' and compact(raw[1][3]) == '옥외배관'
            and [compact(raw[2][c]) for c in (0, 3, 6)] == ['나사식', '용접식', '나사식']
            and [compact(x) for x in raw[3]] == ROLES
            and all(compact(raw[2][c]) == '인/ton' for c in (2, 9)), '연속 표의 공법·직종·단위를 확인할 수 없습니다.')
    labels = [f'옥내 나사식 {name}' for name in ('플랜트 용접공', '특별 인부', '인/ton 열')]
    labels += [f'옥외 용접식 {name}' for name in ('플랜트 용접공', '플랜트 배관공', '특별 인부')]
    labels += [f'옥외 나사식 {name}' for name in ('플랜트 배관공', '플랜트 용접공', '특별 인부', '인/ton 열')]
    return [(n, row, labels) for row in column_lines(page, grid, range(10))]


def prepare(pdf, data):
    with open_registered(pdf) as doc:
        return mapping(doc, data)


def continuation_candidate(pdf):
    with open_registered(pdf) as doc:
        anchor=grid_at(doc[784],ANCHOR)
        sizes=[int(r[0][1]) for r in column_lines(doc[784],anchor,range(1,9))]
        first, second=continuation(doc,785),continuation(doc,786)
        require(len(first)+len(second)==len(sizes) and sizes==sorted(set(sizes)),
                '이어지는 표와 기준 구경 열의 행 수 또는 순서가 다릅니다.')
        candidates = [{'anchor_row': i+1, 'size_mm': size, 'page': page,
                       'row': i+1 if page==785 else i+1-len(first), 'row_bbox': values[0][2],
                       'status': 'alignment_candidate' if page==785 else 'unconfirmed'}
                      for i, (size, (page, values, _)) in enumerate(zip(sizes, first+second))]
        return {'document_hash':PDF_HASH,'pages':[785,786],'anchor_rows':len(sizes),'row_counts':[len(first),len(second)],
                'columns':[{'column':i+1,'heading':label} for i,label in enumerate(first[0][2])],
                'candidates':candidates,
                'grid_boxes':[list(grid_at(doc[p-1],CONTINUED).bbox) for p in (785,786)],
                'status':'manual_review_required',
                'reason':'786쪽 값 표에는 행별 구경과 명시적인 계속 표시가 없습니다. 원문을 열어 대응을 확인하세요.'}


def edition_compare(pdf, old_pdf, digest):
    """Locate the SCH#40 pair inside the 13-1-1 section and compare printed grids."""
    def locate(doc):
        def looks_like_continuation(t):
            if t.col_count!=10 or t.row_count<5:
                return False
            labels=[compact(c) for r in t.extract()[:4] for c in r]
            return '옥내배관' in labels and '옥외배관' in labels and '플랜트용접공' in labels

        def snapshot(page,t):
            printed=t.extract()
            last=t.rows[4].cells
            values=[[(round(y,2),s) for y,s,_ in _lines(page,cell)] if cell else [] for cell in last]
            return {'headings':printed[:4],'rows':printed[4:],
                    'grid':[list(cell) if cell else None for cell in last],
                    'line_counts':[len(lines) for lines in values]}

        start=[i for i,p in enumerate(doc) if any(
            compact(line).startswith('13-1-1플랜트배관설치') and not re.search(r'[·.]{3,}',line)
            for line in p.get_text().splitlines())]
        require(len(start)==1,'13-1-1 플랜트 배관 설치 구역을 하나로 찾을 수 없습니다.')
        matches=[]
        for i in range(start[0],min(len(doc)-1,start[0]+18)):
            if i>start[0] and any(compact(line).startswith('13-1-2') for line in doc[i].get_text().splitlines()):
                break
            grids=list(doc[i].find_tables())
            anchor=[t for t in grids if t.col_count==9 and t.row_count>=5 and
                    'sch#40' in compact(t.extract()[4][0])]
            first=[t for t in grids if looks_like_continuation(t)]
            if len(anchor)==len(first)==1:
                pair=[snapshot(doc[i],t) for t in (anchor[0],first[0])]
                adjacent=[t for t in doc[i+1].find_tables() if looks_like_continuation(t)]
                if len(adjacent)==1:
                    matches.append(([i+1,i+2],[*pair,snapshot(doc[i+1],adjacent[0])]))
        require(len(matches)==1,'SCH#40 기준표와 두 연속 표를 고유하게 식별할 수 없습니다. 원문을 직접 대조하세요.')
        return matches[0]

    with open_registered(old_pdf) as old, open_registered(pdf,digest) as new:
        old_pages,a=locate(old)
        pages,b=locate(new)
    tables=[]
    for label,x,y in zip(('규격 기준표','연속 표 1','연속 표 2'),a,b):
        changes=[]
        for r,(before,after) in enumerate(zip_longest(x['headings']+x['rows'],y['headings']+y['rows']),1):
            for c,(left,right) in enumerate(zip_longest(before or [],after or []),1):
                if left!=right:
                    changes.append({'grid_row':r,'column':c,'before':left,'after':right})
        tables.append({'table':label,'headers_changed':x['headings']!=y['headings'],'values_changed':x['rows']!=y['rows'],
                       'column_positions_changed':x['grid']!=y['grid'],'row_counts_before':x['line_counts'],
                       'row_counts_after':y['line_counts'],'changed_cells':changes})
    return {'document_hash':digest,'old_pages':old_pages,'pages':pages,'page_changed':old_pages!=pages,'tables':tables,
            'calculation_use':'none','identification_basis':'missing'}

# ---------------------------------------------------------------- TASK-011F-7: user review records (never a calculation approval)

REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS plant_continuation_reviews (
    review_id INTEGER PRIMARY KEY, document_hash TEXT NOT NULL, candidate_sha256 TEXT NOT NULL,
    payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL UNIQUE
);
CREATE TRIGGER IF NOT EXISTS plant_continuation_reviews_no_update BEFORE UPDATE ON plant_continuation_reviews
BEGIN SELECT RAISE(ABORT, 'continuation reviews are immutable'); END;
CREATE TRIGGER IF NOT EXISTS plant_continuation_reviews_no_delete BEFORE DELETE ON plant_continuation_reviews
BEGIN SELECT RAISE(ABORT, 'continuation reviews are immutable'); END;
"""
OPINIONS = ('agree', 'disagree', 'hold')
NOT_HUMAN = {'ai', 'auto', 'system', 'gemini', 'exaone', 'claude', 'codex', 'gpt'}


def candidate_digest(candidate):
    """Identity of what the person looked at: the source hash, the printed columns and every candidate row."""
    return sha({k: candidate[k] for k in ('document_hash', 'pages', 'anchor_rows', 'row_counts', 'columns', 'candidates')})


def save_review(con, candidate, data):
    """Store the person's opinion about the row and column candidates. It is evidence for a later reviewer only:
    it creates no mapping, no rule and no calculation approval, and it cannot make an unconfirmed row confirmed."""
    from source_registry import _text
    from db_engine import stamp
    digest = candidate_digest(candidate)
    require(data.get('candidate_sha256') == digest, '화면의 연속 표 후보가 현재 원문의 후보와 다릅니다. 화면을 새로 고쳐 다시 검토하세요.')
    require(data.get('confirmed') is True, '두 쪽의 원문을 열어 대응 후보를 대조했음을 확인하세요.')
    who = _text(data.get('reviewer'), '검토자', 100)
    require(who.casefold() not in NOT_HUMAN, '사람 검토자 이름이 필요합니다.')
    note = _text(data.get('note'), '검토 의견', 1000)
    by_row = {c['anchor_row']: c for c in candidate['candidates']}
    by_column = {c['column']: c for c in candidate['columns']}
    rows, columns = data.get('rows'), data.get('columns') or []
    require(isinstance(rows, list) and rows and isinstance(columns, list), '의견을 남길 행 대응 후보를 하나 이상 선택하세요.')
    for items, known, key in ((rows, by_row, 'anchor_row'), (columns, by_column, 'column')):
        seen = [i.get(key) for i in items if isinstance(i, dict)]
        require(len(seen) == len(items) and len(set(seen)) == len(seen) and all(type(k) is int and k in known for k in seen)
                and all(i.get('opinion') in OPINIONS for i in items), '행·열 후보와 의견(일치·불일치·보류)을 확인하세요.')
    payload = {'record_kind': 'user_opinion', 'calculation_use': 'none', 'code': CODE, 'document_hash': candidate['document_hash'],
               'pages': candidate['pages'], 'candidate_sha256': digest,
               'identification_basis': 'missing' if any(c['status'] == 'unconfirmed' for c in candidate['candidates']) else 'listed',
               'rows': [{'anchor_row': i['anchor_row'], 'size_mm': by_row[i['anchor_row']]['size_mm'], 'page': by_row[i['anchor_row']]['page'],
                         'row': by_row[i['anchor_row']]['row'], 'candidate_status': by_row[i['anchor_row']]['status'], 'opinion': i['opinion']}
                        for i in rows],
               'columns': [{'column': i['column'], 'heading': by_column[i['column']]['heading'], 'opinion': i['opinion']} for i in columns],
               'reviewer': who, 'note': note, 'reviewed_at': stamp()}
    con.executescript(REVIEW_SCHEMA)
    with con:
        con.execute('INSERT OR IGNORE INTO plant_continuation_reviews(document_hash,candidate_sha256,payload_json,payload_sha256) VALUES (?,?,?,?)',
                    (payload['document_hash'], digest, json.dumps(payload, ensure_ascii=False, sort_keys=True), sha(payload)))
        row = con.execute('SELECT review_id FROM plant_continuation_reviews WHERE payload_sha256=?', (sha(payload),)).fetchone()
    return {'review_id': row[0], 'payload_sha256': sha(payload)}


def review_history(con, candidate):
    """Every saved opinion, newest first, each marked against the source and candidate in front of the reviewer."""
    digest = candidate_digest(candidate)
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plant_continuation_reviews'").fetchone():
        return {'candidate_sha256': digest, 'reviews': []}
    now = {c['size_mm']: c for c in candidate['candidates']}
    out = []
    for row in con.execute('SELECT * FROM plant_continuation_reviews ORDER BY review_id DESC'):
        p = json.loads(row['payload_json'])
        require(sha(p) == row['payload_sha256'] and p['document_hash'] == row['document_hash'] and p['candidate_sha256'] == row['candidate_sha256'],
                '저장한 연속 표 검토 기록의 무결성이 일치하지 않습니다.')
        if p['document_hash'] != candidate['document_hash']:
            state = 'document_changed'
        elif p['candidate_sha256'] != digest:
            state = 'candidate_changed'
        else:
            state = 'current'
        moved = [r['size_mm'] for r in p['rows'] if r['size_mm'] not in now
                 or (now[r['size_mm']]['page'], now[r['size_mm']]['row']) != (r['page'], r['row'])]
        out.append({'review_id': row['review_id'], 'payload_sha256': row['payload_sha256'], 'state': state,
                    'needs_review': state != 'current', 'changed_rows': moved if state != 'current' else [], 'payload': p})
    return {'candidate_sha256': digest, 'reviews': out}


def mapping(doc, data):
    first, last, next_page = (data.get(k) for k in ('first_mm', 'last_mm', 'next_page_mm'))
    require(all(type(n) is int and n > 0 for n in (first, last, next_page)) and first <= last,
            '시작·끝 구경과 786쪽 첫 대응 구경을 정수 mm로 지정하세요.')
    page = doc[784]
    grid = grid_at(page, ANCHOR)
    group = [compact(t[1]) for t in _lines(page, grid.rows[4].cells[0])]
    require(group == ['압력배관용', '탄소강관', 'ksd3562', 'sch#40'], 'SCH#40 재질 병합 범위를 확인할 수 없습니다.')
    header = grid.extract()
    require([compact(header[3][c]) for c in range(1, 9)] ==
            ['mm', 'mm', 'mm', 'kg/m', '플랜트용접공', '플랜트배관공', '특별인부', '플랜트배관공']
            and compact(header[1][5]) == '옥내배관' and compact(header[2][5]) == '용접식'
            and compact(header[2][8]) == '나사식', '기준 표의 단위·공법·직종 열을 확인할 수 없습니다.')
    anchor = column_lines(page, grid, range(1, 9))
    lower, adjacent = continuation(doc, 785), continuation(doc, 786)
    sizes = [int(row[0][1]) for row in anchor]
    require(sizes == sorted(set(sizes)) and len(anchor) == len(lower) + len(adjacent)
            and len(lower) < len(sizes) and sizes[len(lower)] == next_page,
            '두 쪽의 연속 행 개수 또는 786쪽 첫 행의 수동 대응이 원문 구경과 다릅니다.')
    require(first in sizes and last in sizes, '검토 범위의 시작·끝이 원문 구경 행에 있어야 합니다.')
    rows = []

    def cells(page_no, kind, values, labels, rownum, first_col=1):
        return [{'id': f'{CODE}:p{page_no}:{kind}:r{rownum}:c{i}', 'page': page_no, 'column': name,
                 'value': text[1], 'bbox': text[2]} for i, (text, name) in enumerate(zip(values, labels), first_col)]

    for i, (size, left, (side_page, side, side_labels)) in enumerate(zip(sizes, anchor, lower + adjacent), 1):
        if first <= size <= last:
            left_labels = ('규격(mm)', '외경(mm)', '두께(mm)', '단위 중량(kg/m)', '옥내 용접식 플랜트 용접공',
                           '옥내 용접식 플랜트 배관공', '옥내 용접식 특별 인부', '옥내 나사식 플랜트 배관공')
            rows.append({'size_mm': size, 'continuation_page': side_page, 'cells': cells(785, 'anchor', left, left_labels, i, 2)
                         + cells(side_page, 'continuation', side, side_labels, i if side_page == 785 else i - len(lower))})
    payload = {'document_hash': PDF_HASH, 'version': VERSION, 'code': CODE, 'division': '기계설비',
               'scope': '압력배관용 탄소강관 KS D3562 SCH#40', 'pages': [785, 786],
               'next_page_mm': next_page, 'rows': rows,
               'calculation_enabled': False,
               'calculation_hold': '등가 중량·작업 위치·이음·할증 및 별도 비용 규정의 적용은 별도로 계산 검증해야 합니다.'}
    return payload, sha(payload)


def handle(server, con, path, data):
    if path == '/api/plant-edition-compare':
        from source_registry import candidate_paths
        candidate_id=data.get('candidate_id')
        require(type(candidate_id) is int,'비교할 등록 원문을 선택하세요.')
        row,pdf,_=candidate_paths(server,con,candidate_id)
        require(row['kind']=='standard','전체 표준품셈 후보만 연속 표 위치를 비교할 수 있습니다.')
        result=edition_compare(pdf,server.pdf,row['sha256'])
        result['prior_reviews']=[r['review_id'] for r in review_history(con,continuation_candidate(server.pdf))['reviews']]
        return result
    if path == '/api/plant-table-candidate':
        from standard_rules import lookup
        candidate=continuation_candidate(server.pdf)
        rule=lookup(con,PDF_HASH,'기계설비:13-1-1:KSD3562-SCH40')
        candidate['approved_rule']=({'rule_id':rule[0]['rule_id'],'revision':rule[0]['revision'],
                                     'sizes':next((s['values'] for s in rule[1]['selectors'] if s['key']=='size_mm'),[])}
                                    if rule else None)
        return candidate
    if path in ('/api/plant-continuation-review', '/api/plant-continuation-history'):
        candidate = continuation_candidate(server.pdf)
        if path == '/api/plant-continuation-review':
            return save_review(con, candidate, data)
        return review_history(con, candidate)
    if path == '/api/plant-table-preview':
        payload, digest = prepare(server.pdf, data)
        return {'payload': payload, 'sha256': digest, 'first_on_786': payload['next_page_mm']}
    if path == '/api/plant-table-approve':
        payload, digest = prepare(server.pdf, data)
        reviewer, checked = data.get('reviewer'), data.get('checked_rows')
        require(data.get('sha256') == digest and data.get('confirmed') is True, '같은 원문 매핑과 원문 대조 확인이 필요합니다.')
        require(isinstance(reviewer, str) and 0 < len(reviewer.strip()) <= 100 and isinstance(checked, list)
                and all(type(r) is int for r in checked) and sorted(checked) == [r['size_mm'] for r in payload['rows']],
                '검토자와 확인한 모든 구경 행을 지정하세요.')
        con.executescript(SCHEMA)
        with con:
            con.execute('INSERT OR IGNORE INTO plant_table_reviews(document_hash,version,mapping_sha256,payload_json,reviewer,reviewed_at) '
                        'VALUES(?,?,?,?,?,?)', (PDF_HASH, VERSION, digest, json.dumps(payload, ensure_ascii=False), reviewer.strip(),
                                               datetime.now().astimezone().isoformat(timespec='seconds')))
            row = con.execute('SELECT review_id FROM plant_table_reviews WHERE mapping_sha256=?', (digest,)).fetchone()
        return {'review_id': row[0], 'sha256': digest}
    with open_registered(server.pdf):
        pass
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plant_table_reviews'").fetchone():
        return {'reviews': []}
    reviews = []
    for row in con.execute('SELECT * FROM plant_table_reviews WHERE document_hash=? AND version=? ORDER BY review_id DESC', (PDF_HASH, VERSION)):
        payload = json.loads(row['payload_json'])
        require(sha(payload) == row['mapping_sha256'], '저장한 원문 근거의 무결성이 일치하지 않습니다.')
        reviews.append({'review_id': row['review_id'], 'sha256': row['mapping_sha256'], 'reviewer': row['reviewer'],
                        'reviewed_at': row['reviewed_at'], 'payload': payload})
    return {'reviews': reviews}


# ---------------------------------------------------------------- TASK-010AB: calculation rule from an approved mapping

ROLE_NAMES = ('플랜트용접공', '플랜트배관공', '특별인부')
METHODS = {('옥내', '용접식'): '옥내 용접식', ('옥내', '나사식'): '옥내 나사식',
           ('옥외', '용접식'): '옥외 용접식', ('옥외', '나사식'): '옥외 나사식'}
TOTALS = {'옥내': '옥내 나사식 인/ton 열', '옥외': '옥외 나사식 인/ton 열'}
# Every note of the section is identified by its own words, so a changed source text stops registration.
NOTES = [  # (phrase in the source note, disposition, condition key or info reason)
    ('→', 'info', '표가 다음 쪽으로 이어진다는 표시'),
    ("[주] ('93", 'info', '주석 개정 연도 표시'),
    ('① 본 품은 Raw Material', 'includes', None),
    ('30%로 간주', 'applicability', 'weight_basis'),
    ('지상 4m 초과', 'applicability', 'height_4m'),
    ('구분이 명확하지 않은 경우에는 옥내를 적용', 'applicability', 'location_class'),
    ('기계실배관은 옥내배관의 50%가산', 'applicability', 'location_class'),
    ('⑥ 공구손료', 'separate_cost_decision', None),
    ('⑦ 예열 및 응력제거', 'separate_review', None),
    ('Alloy Steel', 'applicability', 'carbon_sch40'),
    ('두께가 다를 경우 단위 중량에 비례', 'applicability', 'carbon_sch40'),
    ('⑩ 외경은 참고 치수', 'info', '외경은 계산에 쓰지 않는다'),
    ('특수 비계공을 별도 계상', 'separate_review', None),
    ('KS 1급', 'applicability', 'ndt_ks1'),
    ('설계압력 5', 'applicability', 'plant_roles'),
    ('[참 고] 규격이 같고 두께가 다른 경우', 'info', '두께 비례 계산 방법(⑨): 표 두께가 아니면 계산 보류'),
    ('Cm : 구하고자 하는 두께의 톤당품', 'info', '두께 비례 계산 방법의 연속 수식(⑨): 계산 보류'),
    ('[별 표] 재질에 따른 배관용접품 할증률', 'info', '합금강 할증률표(⑧): 합금강이면 계산 보류'),
    ('[비고] 탄소강관용접품에 본 비율을 가산', 'info', '합금강 할증률표의 비고(⑧): 합금강이면 계산 보류'),
]
CONDITIONS = {
    'weight_basis': ('물량(ton)은 Fitting·Bracket·Support·Valve류 중량을 포함한 현장 설치중량이고, 그 비중을 원문 기준 30%대로 보며 '
                     '공장 제작조립품이 아닙니까? 현장 제작·설치 PIPE RACK은 Support류에서 빼고 별도 계상합니다. (비중 증감·공장 제작 보정은 미지원)',
                     ['해당', '다름 또는 확인 필요']),
    'height_4m': ('배관설치 높이가 지상 4m 이하입니까? (4m 초과 매 4m 3% 가산은 미지원)', ['4m 이하', '4m 초과 또는 확인 필요']),
    'location_class': ('기계실배관 또는 옥외매설관이 아닙니까? (기계실 50% 가산·옥외매설 30% 감은 미지원. 구분이 불명확하면 [주]④에 따라 옥내 선택)',
                       ['해당 없음', '기계실배관·옥외매설관 또는 확인 필요']),
    'carbon_sch40': ('압력배관용 탄소강관 KS D3562 SCH#40이며 표의 두께와 같습니까? (합금강 할증·두께 비례 계산은 미지원)',
                     ['해당', '합금강·다른 두께 또는 확인 필요']),
    'ndt_ks1': ('비파괴검사가 KS 1급 기준이 아닙니까? (KS 1급의 100% 범위 내 가산은 별도 결정 필요)', ['KS 1급 아님', 'KS 1급 또는 확인 필요']),
    'plant_roles': ('유해가스가 있거나 설계압력이 5㎏/㎠ 이상인 배관입니까? (아니면 플랜트 직종을 일반 직종으로 바꿔야 해 계산 보류)',
                    ['해당', '아님 또는 확인 필요']),
}


def row_lines(row):
    """Lines of one reviewed size row. A row whose role values do not add up to its printed 인/ton total is held."""
    from decimal import Decimal as D
    v = {c['column']: c for c in row['cells']}
    lines = []
    for (place, method), prefix in METHODS.items():
        cells = [v[f'{prefix} {name}'] for name in ('플랜트 용접공', '플랜트 배관공', '특별 인부')]
        total = v[TOTALS[place]]
        if sum(D(c['value']) for c in cells) != D(total['value']):
            return [], f"{row['size_mm']}mm {prefix}: 직종 합계 ≠ 원문 인/ton {total['value']}"
        lines.append({'select': {'size_mm': str(row['size_mm']), 'location': place, 'joint': method},
                      'phase': 'install', 'total_cell': total['id'],
                      'resources': [{'name': n, 'kind': 'labor', 'unit': '인·일', 'factor': c['value'], 'cell': c['id']}
                                    for n, c in zip(ROLE_NAMES, cells)]})
    return lines, None


def rule_payload(doc, con, sec, ev, spec, digest):
    from standard_rules import EXTRACTOR_VERSION, SPEC_VERSION
    require(set(spec) == {'spec', 'division', 'code', 'page', 'calculation_type', 'phase', 'plant_pipe_scope'}
            and spec['spec'] == SPEC_VERSION and spec['code'] == CODE and spec['page'] == 779 and spec['division'] == '기계설비'
            and spec['calculation_type'] == 'per_unit' and spec['phase'] == 'install' and digest == PDF_HASH,
            '13-1-1 플랜트 배관 규칙은 등록 원문 779쪽의 설치 단위당 품으로만 지정합니다.')
    found, digest_map = mapping(doc, spec['plant_pipe_scope'])
    row = con is not None and con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plant_table_reviews'").fetchone()
    row = row and con.execute('SELECT * FROM plant_table_reviews WHERE mapping_sha256=? AND document_hash=? AND version=?',
                              (digest_map, PDF_HASH, VERSION)).fetchone()
    require(row, '이 범위의 플랜트 배관 원문 매핑이 아직 검토·승인되지 않았습니다. 관리 화면의 원문 검토를 먼저 승인하세요.')
    require(json.loads(row['payload_json']) == found, '승인한 원문 매핑과 현재 원문 판독이 다릅니다.')
    notes = {e['evidence_id']: e for e in ev if e['kind'] == 'note'}
    disp, reasons, conds, matched = {}, {}, {}, []
    for nid, e in notes.items():
        hit = [x for x in NOTES if x[0] in e['text']]
        require(len(hit) == 1, f'{nid} 원문 주석을 처리 규칙 하나로 식별할 수 없습니다. 등록 보류: {e["text"][:40]}')
        matched.append(hit[0][0])
        _, d, extra = hit[0]
        disp[nid] = d
        if d == 'info':
            reasons[nid] = extra
        elif d == 'applicability':
            conds.setdefault(extra, []).append(nid)
    require(sorted(matched) == sorted(x[0] for x in NOTES) and set(conds) == set(CONDITIONS), '13-1-1 원문 주석 구성이 검토한 원문과 다릅니다.')
    lines, held = [], []
    for r in found['rows']:
        got, problem = row_lines(r)
        lines += got
        held += [problem] if problem else []
    require(lines, '계산에 쓸 수 있는 원문 행이 없습니다.')
    by_cell = {c['id']: (r['size_mm'], c) for r in found['rows'] for c in r['cells']}
    used = {x['cell'] for line in lines for x in line['resources']} | {line['total_cell'] for line in lines}
    evidence = {i: {'kind': 'cell', 'pdf_page': by_cell[i][1]['page'], 'value': by_cell[i][1]['value'], 'unit': '인/ton',
                    'row_path': [str(by_cell[i][0])], 'col_path': [by_cell[i][1]['column']], 'bbox': by_cell[i][1]['bbox']} for i in used}
    evidence.update({nid: {'kind': 'note', 'pdf_page': e['pdf_page'], 'text': e['text']} for nid, e in notes.items()})
    conditions = [{'key': 'target_confirm', 'label': '작업 대상이 압력배관용 탄소강관 KS D3562 SCH#40의 플랜트 배관 설치(Raw Material 기준)에 해당합니까?',
                   'options': ['해당', '해당 아님'], 'required': '해당',
                   'evidence_ids': [nid for nid, d in disp.items() if d == 'includes']}]
    conditions += [{'key': k, 'label': label, 'options': options, 'required': options[0], 'evidence_ids': conds[k]}
                   for k, (label, options) in CONDITIONS.items()]
    included = [nid for nid, d in disp.items() if d == 'includes'] + conds['weight_basis']
    conditions.append({'key': 'valve_scope', 'label': '이 배관 구간의 밸브 취부를 13-1-3 등 별도 밸브 품으로 따로 계상하지 않습니까? '
                       '([주]① 밸브류 취부 포함, [주]② 설치중량에 밸브 포함 — 따로 계상하면 중복)',
                       'options': ['따로 계상하지 않음', '별도 밸브 품 계상 또는 확인 필요'], 'required': '따로 계상하지 않음', 'evidence_ids': included})

    def note(kind):
        return [{'note_id': nid, 'text': notes[nid]['text']} for nid, d in disp.items() if d == kind]
    return {'schema': 'rule-payload-v1', 'rule_key': '기계설비:13-1-1:KSD3562-SCH40', 'document_hash': digest, 'extractor': EXTRACTOR_VERSION,
            'excerpt_sha256': sec['excerpt_sha256'], 'spec_sha256': sha(spec), 'division': ev[0]['division'], 'chapter': ev[0]['chapter'],
            'code': CODE, 'page': 779, 'title': f"{sec['title']} · 압력배관용 탄소강관 KS D3562 SCH#40",
            'pages': sorted({e['pdf_page'] for e in evidence.values()}), 'calculation_type': 'per_unit', 'phases': ['install'],
            'quantity': {'unit': 't', 'base_quantity': '1'},  # 원문 인/ton; the design screen's ton unit is 't'
            'selectors': [{'key': 'size_mm', 'label': '배관 규격(mm, 원문 행)', 'kind': 'size',
                           'values': list(dict.fromkeys(line['select']['size_mm'] for line in lines))},
                          {'key': 'location', 'label': '배관 구분(옥내/옥외)', 'kind': 'choice', 'values': ['옥내', '옥외']},
                          {'key': 'joint', 'label': '접합 방식', 'kind': 'choice', 'values': ['용접식', '나사식']}],
            'unavailable': [], 'held_rows': held, 'conditions': conditions, 'lines': lines, 'adjustments': [],
            'expenses': [{'id': f'{CODE}-{nid}', 'kind': 'separate_cost_decision', 'phases': ['install'], 'evidence': notes[nid]['text'], 'note_id': nid}
                         for nid, d in disp.items() if d == 'separate_cost_decision'],
            'includes': note('includes'), 'separate_review': note('separate_review'), 'dispositions': disp, 'info_reasons': reasons,
            'unused_tables': {}, 'base_rule': None, 'evidence': evidence,
            'source_mapping': {'review_id': row['review_id'], 'mapping_sha256': digest_map, 'version': VERSION,
                               'reviewer': row['reviewer'], 'reviewed_at': row['reviewed_at']}}
