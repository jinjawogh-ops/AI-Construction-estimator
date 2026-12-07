"""TASK-005B: material and equipment price candidates. Nothing is applied automatically.

Candidates are immutable records with their source. Search never orders by price and never preselects.
Selecting one requires a named person, a reason, and explicit evidence for anything the source does not
state (VAT, transport, an older publication); the result is the same price entry the existing engines
already validate (material_engine.price_amount / expense_engine equipment quote). Installed or composite
unit prices (material + labour) can never be used as material prices. No VAT or unit conversion happens.
"""
from __future__ import annotations
import argparse, csv, hashlib, io, json, re, sqlite3, unicodedata
from contextlib import closing
from datetime import date
from decimal import Decimal as D, InvalidOperation
from pathlib import Path
from db_engine import connect as base_connect, dumps, stamp
from material_engine import canonical
from standard_rules import migrate as migrate_base

SCHEMA = '''
CREATE TABLE IF NOT EXISTS price_candidates (
    candidate_id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('material','equipment')),
    name TEXT NOT NULL, spec TEXT NOT NULL, unit TEXT NOT NULL, price_krw TEXT NOT NULL,
    source_type TEXT NOT NULL, source_name TEXT NOT NULL, source_date TEXT NOT NULL,
    payload_json TEXT NOT NULL, registered_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS price_selections (
    selection_id INTEGER PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES price_candidates(candidate_id),
    reviewer TEXT NOT NULL CHECK(length(trim(reviewer))>0), reason TEXT NOT NULL CHECK(length(trim(reason))>0),
    entry_json TEXT NOT NULL, selected_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS price_candidates_no_update BEFORE UPDATE ON price_candidates
BEGIN SELECT RAISE(ABORT,'price candidates are immutable; register a new record'); END;
CREATE TRIGGER IF NOT EXISTS price_candidates_no_delete BEFORE DELETE ON price_candidates
BEGIN SELECT RAISE(ABORT,'price candidates are immutable'); END;
CREATE TRIGGER IF NOT EXISTS price_selections_no_update BEFORE UPDATE ON price_selections
BEGIN SELECT RAISE(ABORT,'price selections are immutable'); END;
CREATE TRIGGER IF NOT EXISTS price_selections_no_delete BEFORE DELETE ON price_selections
BEGIN SELECT RAISE(ABORT,'price selections are immutable'); END;
'''
PRICE_BASES = {'material': ('material_only', 'installed_composite', 'unknown'), 'equipment': ('equipment_rental', 'unknown')}
SOURCE_TYPES = ('official_file', 'official_api', 'supplier_quote', 'licensed_manual', 'user_input')
OLD_AFTER_DAYS = 180
PPS_COLUMNS = ['공통자재구분', '자재코드', '자원명', '자원규격명', '단위', '재료비단가', '비고내용']
PPS_PAGE = 'https://www.data.go.kr/data/15151386/fileData.do'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def migrate(path):
    """Add the price tables with the shared backup-first migration."""
    return migrate_base(path, 'price_candidates', SCHEMA)


LABELS = {'name': '품명', 'material': '재질', 'spec': '규격', 'unit': '단위', 'source_name': '공급사·자료명', 'source_date': '견적일·자료 기준일',
          'evidence': '확인 근거', 'vat_evidence': '부가세 별도 확인 근거', 'transport_evidence': '운반 조건 확인 근거',
          'transport_review': '운반비 미포함 처리 근거', 'older_source_reason': '과거(이전 발표) 가격 적용 사유'}


def _text(record, key, required=True):
    value = record.get(key)
    if value in (None, ''):
        require(not required, f'{LABELS.get(key, key)}({key}) 항목이 필요합니다.')
        return ''
    require(isinstance(value, str) and len(value) <= 2000, f'{key} 형식 오류')
    return value.strip()


def _price(value):
    try:
        x = D(str(value).replace(',', ''))
    except (InvalidOperation, ValueError):
        raise ValueError(f'단가 형식 오류: {value!r}') from None
    require(x.is_finite() and x > 0, '단가는 양수여야 합니다. 0원·빈 값은 가격 후보가 아닙니다.')
    return format(x, 'f')


def normalize(record):
    """One validated candidate. Unknown VAT/transport stay 'unknown'; nothing is filled in."""
    require(isinstance(record, dict), '가격 후보는 객체여야 합니다.')
    kind = record.get('kind')
    require(kind in PRICE_BASES, '구분(재료 material / 장비 equipment)을 선택하세요.')
    out = {'kind': kind, 'name': _text(record, 'name'), 'material': _text(record, 'material', False),
           'spec': _text(record, 'spec'), 'unit': _text(record, 'unit'), 'price_krw': _price(record.get('price_krw')),
           'price_basis': record.get('price_basis', 'unknown'), 'vat': record.get('vat', 'unknown'),
           'transport': record.get('transport', 'unknown'), 'inclusions': _text(record, 'inclusions', False),
           'source_type': record.get('source_type'), 'source_name': _text(record, 'source_name'),
           'source_url': _text(record, 'source_url', False), 'source_date': _text(record, 'source_date'),
           'source_period': _text(record, 'source_period', False), 'official_item_id': _text(record, 'official_item_id', False),
           'valid_until': _text(record, 'valid_until', False), 'evidence': _text(record, 'evidence')}
    require(out['price_basis'] in PRICE_BASES[kind], '가격 성격(price_basis) 오류')
    require(out['vat'] in ('excluded', 'included', 'unknown') and out['transport'] in ('included', 'excluded', 'unknown'), 'VAT·운반 조건 값 오류')
    require(out['source_type'] in SOURCE_TYPES, '출처 유형 오류')
    date.fromisoformat(out['source_date'])
    if out['valid_until']:
        date.fromisoformat(out['valid_until'])
    return out


def register(con, records):
    """Insert validated candidates; identical records are kept once. Returns (new ids, already present)."""
    rows = [normalize(r) for r in records]
    new, present = [], 0
    with con:
        for r in rows:
            cid = hashlib.sha256(dumps(r).encode('utf-8')).hexdigest()
            if con.execute('SELECT 1 FROM price_candidates WHERE candidate_id=?', (cid,)).fetchone():
                present += 1
                continue
            con.execute('INSERT INTO price_candidates VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                        (cid, r['kind'], r['name'], r['spec'], r['unit'], r['price_krw'], r['source_type'], r['source_name'], r['source_date'], dumps(r), stamp()))
            new.append(cid)
    return new, present


def read_pps_periodic(path, dataset_date, source_period=None):
    """조달청_공사원가_정기자재단가 CSV (public file data, material unit price column)."""
    raw = Path(path).read_bytes()
    try:
        content = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        content = raw.decode('cp949')
    rows = list(csv.reader(io.StringIO(content)))
    require(rows and rows[0] == PPS_COLUMNS, f'열 구성이 다릅니다: {rows[0] if rows else None}')
    digest = hashlib.sha256(raw).hexdigest()
    records, skipped = [], []
    for number, row in enumerate(rows[1:], 2):
        v = dict(zip(PPS_COLUMNS, row)) if len(row) == len(PPS_COLUMNS) else None
        try:
            require(v and v['자원명'].strip() and v['자원규격명'].strip() and v['단위'].strip(), '필수 값 없음')
            records.append(normalize({
                'kind': 'material', 'name': v['자원명'], 'spec': v['자원규격명'], 'unit': v['단위'], 'price_krw': v['재료비단가'],
                'price_basis': 'material_only',  # the dataset column is the material unit price
                'vat': 'unknown', 'transport': 'unknown', 'source_type': 'official_file',
                'source_name': '조달청 공사원가 정기자재단가(공공데이터포털 파일데이터)', 'source_url': PPS_PAGE,
                'source_date': dataset_date, 'source_period': source_period or v['비고내용'], 'official_item_id': v['자재코드'],
                'evidence': f'{Path(path).name} sha256={digest} 행 {number} ({v["공통자재구분"]}, 비고 {v["비고내용"]})'}))
        except ValueError as ex:
            skipped.append({'row': number, 'reason': str(ex)})
    return records, skipped


def read_quotes(path):
    """Manual registration: a JSON list or a UTF-8 CSV whose headers are the candidate field names."""
    p = Path(path)
    if p.suffix.lower() == '.json':
        data = json.loads(p.read_text(encoding='utf-8-sig'))
        require(isinstance(data, list), '견적 JSON은 목록이어야 합니다.')
    else:
        data = list(csv.DictReader(io.StringIO(p.read_text(encoding='utf-8-sig'))))
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    out = []
    for i, r in enumerate(data, 1):
        r = {k: v for k, v in r.items() if v not in (None, '')}
        require(r.get('source_type') in ('supplier_quote', 'licensed_manual', 'user_input'), '수동 등록은 견적·이용 권한 자료·직접 입력만 가능합니다.')
        r.setdefault('evidence', f'{p.name} sha256={digest} {i}번째 항목')
        out.append(r)
    return out


# ---------------------------------------------------------------- search

def _blob(text):
    text = unicodedata.normalize('NFKC', text).casefold().replace('φ', 'ø').replace('㎜', 'mm')
    return ' '.join(text.split())


def _has(blob, token):
    if re.fullmatch(r'\d+(?:\.\d+)?(?:mm)?', token):  # 100 must not match 1000 or 0.100
        return re.search(r'(?<![\d.])' + re.escape(token.removesuffix('mm')) + r'(?![\d.])', blob) is not None
    return token in blob


def newer_publication(con, r):
    """Date of a newer publication than this price, if one is known: a recorded new official publication
    (official data only) or a later record of the same item from the same source. Age does not matter."""
    dates = []
    if r['source_type'] in ('official_file', 'official_api') and con.execute("SELECT 1 FROM sqlite_master WHERE name='source_checks'").fetchone():
        for row in con.execute("SELECT detail_json FROM source_checks WHERE source_key='material' AND result='new_found'"):
            detail = json.loads(row['detail_json'])
            published = detail.get('published_on')
            source_url = detail.get('price_source_url')
            if published and (not source_url or source_url == r.get('source_url')):
                dates.append(published)
    if r['official_item_id']:
        for row in con.execute('SELECT payload_json, source_date FROM price_candidates WHERE source_name=? AND source_date>? AND instr(payload_json,?)>0',
                               (r['source_name'], r['source_date'], r['official_item_id'])):
            if json.loads(row['payload_json'])['official_item_id'] == r['official_item_id']:
                dates.append(row['source_date'])
    newer = [d for d in dates if d > r['source_date']]
    return max(newer) if newer else None


def is_older(r, as_of, newer):
    return bool(newer) or (date.fromisoformat(as_of) - date.fromisoformat(r['source_date'])).days > OLD_AFTER_DAYS


def needs(r, as_of, newer):
    """Which confirmations a person has to supply before this candidate can be selected."""
    out = []
    if r['vat'] == 'unknown':
        out.append('vat_evidence')
    if r['kind'] == 'material' and r['transport'] == 'unknown':
        out += ['includes_transport', 'transport_evidence']
    if is_older(r, as_of, newer):
        out.append('older_source_reason')
    return out


def warnings_for(r, as_of, newer=None):
    out = []
    if newer:
        out.append(f'더 새 발표 자료({newer})가 있음: 이전 자료')
    if r['price_basis'] != 'material_only' and r['kind'] == 'material':
        out.append('시공비 포함 또는 성격 미확인 단가: 재료비로 사용할 수 없음' if r['price_basis'] == 'installed_composite' else '가격 성격 미확인')
    if r['vat'] != 'excluded':
        out.append('부가세 포함 단가: 자동 환산하지 않으므로 사용 불가' if r['vat'] == 'included' else '부가세 포함 여부 미확인')
    if r['transport'] == 'unknown':
        out.append('운반비 포함 조건 미확인')
    age = (date.fromisoformat(as_of) - date.fromisoformat(r['source_date'])).days
    if age > OLD_AFTER_DAYS or age < 0:
        out.append(f"이전 발표 자료({r['source_period'] or r['source_date']}) · 기준일과 {age}일 차이" if age >= 0 else '기준일 이후 자료')
    if r['valid_until'] and r['valid_until'] < as_of:
        out.append('유효기간 만료')
    return out


def describe(con, candidate_id, r, as_of):
    """One candidate with the warnings and the confirmations a selection on `as_of` would need."""
    newer = newer_publication(con, r)
    return {'candidate_id': candidate_id, **r, 'warnings': warnings_for(r, as_of, newer),
            'past_price': is_older(r, as_of, newer), 'newer_publication': newer, 'needs': needs(r, as_of, newer),
            'status': '선택 기록 있음' if con.execute('SELECT 1 FROM price_selections WHERE candidate_id=?', (candidate_id,)).fetchone() else '미확인'}


def search(con, query, kind='material', unit=None, as_of=None, limit=50):
    """All words must appear in name+spec. Newest source first, then name and spec: never by price."""
    tokens = [t for t in re.split(r'[\s,]+', _blob(query)) if t]
    require(tokens, '검색어를 입력하세요.')
    as_of = as_of or date.today().isoformat()
    found = []
    for row in con.execute('SELECT candidate_id, payload_json FROM price_candidates WHERE kind=?', (kind,)):
        r = json.loads(row['payload_json'])
        blob = _blob(r['name'] + ' ' + r['spec'] + ' ' + r['material'])
        if all(_has(blob, t) for t in tokens) and (unit is None or canonical(unit) == canonical(r['unit'])):
            found.append((row['candidate_id'], r))
    found.sort(key=lambda x: (x[1]['name'], x[1]['spec'], x[1]['unit'], x[1]['official_item_id']))
    found.sort(key=lambda x: x[1]['source_date'], reverse=True)
    return {'total': len(found), 'shown': min(len(found), limit), 'results': [describe(con, cid, r, as_of) for cid, r in found[:limit]],
            'ordering': '최신 출처일, 품명·규격 순(가격순 아님)', 'preselected': None}


def get(con, candidate_id):
    rows = con.execute('SELECT * FROM price_candidates WHERE substr(candidate_id,1,?)=?', (len(candidate_id), candidate_id)).fetchall()
    require(len(candidate_id) >= 16 and len(rows) == 1, '가격 후보 ID를 정확히 지정하세요(16자 이상).')
    r = json.loads(rows[0]['payload_json'])
    require(hashlib.sha256(dumps(r).encode('utf-8')).hexdigest() == rows[0]['candidate_id'], '가격 후보 무결성 확인 실패')
    return rows[0]['candidate_id'], r


# ---------------------------------------------------------------- selection

def _confirmed(r, design_date, checks, newer):
    """Evidence the user must supply for what the source does not say. Returns the extra inclusions text."""
    require(r['vat'] != 'included', '부가세 포함 단가는 사용할 수 없습니다(임의 환산 금지). VAT 별도 단가를 확인하세요.')
    notes = []
    if r['vat'] == 'unknown':
        notes.append('VAT 별도 확인 근거: ' + _text(checks, 'vat_evidence'))
    require(r['source_date'] <= design_date, '설계기준일보다 늦은 가격 자료입니다.')
    require(not r['valid_until'] or r['valid_until'] >= design_date, '유효기간이 지난 가격입니다.')
    if is_older(r, design_date, newer):
        notes.append(f"이전 발표 자료({r['source_period'] or r['source_date']}) 적용 사유: " + _text(checks, 'older_source_reason'))
    require(checks.get('no_overlap') is True, '다른 비용과 중복되지 않음을 확인해야 합니다.')
    return notes


def _record(con, candidate_id, reviewer, reason, entry, checks):
    """Store the selection and return the entry tagged with its record id, so later calculations can verify it."""
    require(isinstance(reviewer, str) and reviewer.strip() and isinstance(reason, str) and reason.strip(), '검토자와 선정 사유가 필요합니다.')
    older = checks.get('older_source_reason')
    with con:
        selection = con.execute('SELECT COALESCE(MAX(selection_id),0)+1 FROM price_selections').fetchone()[0]
        entry = {**entry, 'selection_id': selection}
        if isinstance(older, str) and older.strip():
            entry['older_source_reason'] = older.strip()
        con.execute('INSERT INTO price_selections VALUES (?,?,?,?,?,?)',
                    (selection, candidate_id, reviewer.strip(), reason.strip(), dumps(entry), stamp()))
    return entry


def verify_entry(con, entry, design_date):
    """Before calculating: a store-derived price must equal its selection record and still be acceptable.
    Only the two re-confirmation boxes may differ (the screen clears them when the work item changes)."""
    def core(e):
        return {k: v for k, v in e.items() if k not in ('confirmed', 'no_overlap')}
    exists = con.execute("SELECT 1 FROM sqlite_master WHERE name='price_selections'").fetchone()
    row = con.execute('SELECT candidate_id, entry_json FROM price_selections WHERE selection_id=?', (entry.get('selection_id'),)).fetchone() \
        if exists and type(entry.get('selection_id')) is int else None
    require(row and core(json.loads(row['entry_json'])) == core(entry), '선정 기록과 다른 가격 항목입니다. 가격 후보를 다시 검색해 선정하세요.')
    _, r = get(con, row['candidate_id'])
    label = f"{r['name']} {r['spec']}"
    require(r['source_date'] <= design_date, f'선정한 가격 자료가 설계기준일보다 늦습니다: {label}')
    require(not r['valid_until'] or r['valid_until'] >= design_date, f'선정한 가격의 유효기간이 지났습니다. 다시 선정하세요: {label}')
    if is_older(r, design_date, newer_publication(con, r)):
        require(entry.get('older_source_reason'), f'선정 뒤 이전 자료가 되었습니다(새 발표 또는 180일 경과). 적용 사유를 기록해 다시 선정하세요: {label}')


def official_spelling(line, record, reason):
    """Only normalize presentation of the same sequence of physical attributes."""
    require(record['source_type'] in ('official_file', 'official_api'), '공식 가격 자료에서만 표기를 변경할 수 있습니다.')
    require(isinstance(reason, str) and reason.strip(), '규격 변경의 검토 근거를 기록하세요.')
    before = {k: line.get(k) for k in ('name', 'material', 'spec', 'unit')}
    require(unicodedata.normalize('NFKC', str(before['unit'] or '').strip()) ==
            unicodedata.normalize('NFKC', record['unit'].strip()), '물리 단위가 다른 후보는 공식 표기로 변경할 수 없습니다.')
    def tokens(text):
        require(isinstance(text, str) and text.strip(), '비어 있는 규격을 변경할 수 없습니다.')
        text = unicodedata.normalize('NFKC', text).replace('×', '*').replace('φ', 'Φ').replace('Ø', 'Φ')
        return re.findall(r'\d+(?:\.\d+)?|[a-zA-Z]+|[가-힣]+|[^\s,]', text)
    def attributes(text):
        parts, name = tokens(text), tokens(record['name'])
        return parts[len(name):] if parts[:len(name)] == name else parts
    require(attributes(before['spec']) == attributes(record['spec']), '구경·압력·형식 등 실제 규격의 일치를 확인할 수 없습니다.')
    after = {**before, 'spec': record['spec']}
    return after, {'before': before, 'after': after, 'reason': reason.strip()}


def select_material(con, candidate_id, line, design_date, reviewer, reason, checks):
    """Price entry for a draft material line. The line's name, spec and unit must be the candidate's own."""
    cid, r = get(con, candidate_id)
    require(r['kind'] == 'material', '재료 가격 후보가 아닙니다.')
    require(r['price_basis'] == 'material_only', '재료비 단가가 아닙니다(시공비 포함 단가·성격 미확인 단가 사용 불가).')
    change = None
    if checks.get('adopt_official') is True:
        line, change = official_spelling(line, r, checks.get('spelling_reason'))
    for key in ('name', 'spec', 'unit'):
        require(canonical(str(line.get(key) or '')) == canonical(r[key]), f'자재의 {LABELS[key]}({key})이 가격 후보와 다릅니다: 자동 적용하지 않습니다. (후보 {r[key]!r})')
    material = (line.get('material') or '').strip()
    require(material, '자재의 재질을 입력하세요.')
    if r['material']:
        require(canonical(material) == canonical(r['material']), '재질이 가격 후보와 다릅니다.')
    else:
        require(canonical(material) in canonical(r['spec']), '후보에 재질 항목이 없습니다. 재질은 공식 규격 문구에 있는 표현이어야 합니다.')
    notes = _confirmed(r, design_date, checks, newer_publication(con, r))
    if r['transport'] == 'unknown':
        require(type(checks.get('includes_transport')) is bool, '운반비 포함 여부를 확인해야 합니다.')
        includes_transport = checks['includes_transport']
        notes.append('운반 조건 확인 근거: ' + _text(checks, 'transport_evidence'))
    else:
        includes_transport = r['transport'] == 'included'
    transport_review = None
    if not includes_transport:
        transport_review = _text(checks, 'transport_review')
    entry = {'id': cid[:16], 'name': line['name'], 'material': material, 'spec': line['spec'], 'unit': line['unit'],
             'basis': 'quantity', 'krw_per_unit': r['price_krw'], 'vat_excluded': True, 'includes_transport': includes_transport,
             'source': f"{r['source_name']} | 품목 {r['official_item_id'] or '식별자 없음'} | {r['evidence']} | 후보 {cid[:16]}",
             'source_date': r['source_date'],
             'inclusions': '; '.join(filter(None, [r['inclusions']] + notes + [f'선정: {reviewer} - {reason}'])),
             'confirmed': True, 'no_overlap': True}
    if transport_review:
        entry['transport_review'] = transport_review
    if change:
        entry['spec_change'] = {**change, 'reviewer': reviewer}
    if r['valid_until']:
        entry['valid_until'] = r['valid_until']
    return _record(con, cid, reviewer, reason, entry, checks)


def select_equipment(con, candidate_id, spec, design_date, reviewer, reason, checks):
    """Expense-review equipment quote (원/대·일 only; hourly or monthly prices are not converted)."""
    cid, r = get(con, candidate_id)
    require(r['kind'] == 'equipment' and r['price_basis'] == 'equipment_rental', '장비 임대 가격 후보가 아닙니다.')
    require(canonical(r['unit']) == canonical('대·일'), f"장비 단가 단위는 대·일이어야 합니다(후보 {r['unit']}): 시간·월 단가는 환산하지 않습니다.")
    require(canonical(spec or '') == canonical(r['spec']), '선정한 장비 규격이 가격 후보와 다릅니다.')
    notes = _confirmed(r, design_date, checks, newer_publication(con, r))
    entry = {'status': 'quoted', 'spec': spec, 'unit': '원/대·일', 'krw_per_day': r['price_krw'],
             'source': f"{r['source_name']} | {r['evidence']} | 후보 {cid[:16]}", 'source_date': r['source_date'],
             'inclusions': '; '.join(filter(None, [r['inclusions']] + notes + [f'선정: {reviewer} - {reason}'])),
             'confirmed': True, 'no_overlap': True}
    return _record(con, cid, reviewer, reason, entry, checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--db', type=Path, required=True)
    sub = parser.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('import-pps'); a.add_argument('csv', type=Path); a.add_argument('--dataset-date', required=True, help='데이터셋 기준일 YYYY-MM-DD')
    a = sub.add_parser('import-quotes'); a.add_argument('file', type=Path)
    a = sub.add_parser('search'); a.add_argument('query'); a.add_argument('--kind', default='material', choices=list(PRICE_BASES)); a.add_argument('--unit'); a.add_argument('--as-of')
    a = sub.add_parser('select', help='write the draft price entry for one chosen candidate')
    a.add_argument('candidate_id'); a.add_argument('request', type=Path, help='JSON: line 또는 spec, design_date, reviewer, reason, checks'); a.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    backup = migrate(args.db)
    if backup:
        print('기존 DB를 백업했습니다:', backup.name)
    with closing(base_connect(args.db)) as con:
        if args.cmd == 'import-pps':
            records, skipped = read_pps_periodic(args.csv, args.dataset_date)
            new, present = register(con, records)
            print(json.dumps({'read': len(records), 'new': len(new), 'already_present': present, 'skipped': len(skipped), 'skipped_first': skipped[:5]}, ensure_ascii=False))
        elif args.cmd == 'import-quotes':
            new, present = register(con, read_quotes(args.file))
            print(json.dumps({'new': new, 'already_present': present}, ensure_ascii=False))
        elif args.cmd == 'search':
            print(json.dumps(search(con, args.query, args.kind, args.unit, args.as_of), ensure_ascii=False, indent=1))
        else:
            q = json.loads(args.request.read_text(encoding='utf-8-sig'))
            if 'line' in q:
                entry = select_material(con, args.candidate_id, q['line'], q['design_date'], q.get('reviewer'), q.get('reason'), q.get('checks', {}))
            else:
                entry = select_equipment(con, args.candidate_id, q.get('spec'), q['design_date'], q.get('reviewer'), q.get('reason'), q.get('checks', {}))
            with args.out.open('x', encoding='utf-8') as f:
                json.dump(entry, f, ensure_ascii=False, indent=1)
            print('초안에 넣을 가격 항목을 저장했습니다. 적용 선택(selected_price_id)과 계산은 사용자가 합니다.')


if __name__ == '__main__':
    main()
