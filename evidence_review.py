"""Append-only, source-scoped observations for printed units and held cells."""
import json
from contextlib import closing
import sqlite3

from ai_assist.evidence import EXTRACTOR_VERSION, build_section, compact
from source_registry import _text, version_paths
from standard_rules import PDF_HASH, open_registered, require, sha
from db_engine import dumps, stamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence_unit_reviews (
    review_id INTEGER PRIMARY KEY, document_hash TEXT NOT NULL, section_page INTEGER NOT NULL,
    code TEXT NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL UNIQUE
);
CREATE TRIGGER IF NOT EXISTS evidence_reviews_no_update BEFORE UPDATE ON evidence_unit_reviews
BEGIN SELECT RAISE(ABORT,'immutable evidence review'); END;
CREATE TRIGGER IF NOT EXISTS evidence_reviews_no_delete BEFORE DELETE ON evidence_unit_reviews
BEGIN SELECT RAISE(ABORT,'immutable evidence review'); END;
"""

# What a printed number is. This only labels the value for the reviewer; it never supplies or confirms a unit and never
# changes the calculation status. Equipment hours and coefficients must not be read as labour or work quantities.
CATEGORIES = {
    'service_life_hours': ('장비 내용시간', '장비의 내용시간(시간). 노무 공량이나 시공량이 아닙니다.'),
    'annual_operating_hours': ('연간 표준가동시간', '장비의 연간 표준가동시간. 노무 공량이나 시공량이 아닙니다.'),
    'hourly_cost_coefficient': ('시간당 손료계수(10⁻⁷)', '시간당 손료 계산용 지수 표기 계수. 수량 단위가 아닙니다.'),
    'work_output': ('시공량(작업량)', '표 제목의 기준(일당·인 등)이 하나의 수량 단위로 확인돼야 합니다.'),
    'size_spec': ('규격 선택값(mm)', '행·열을 고르는 규격 치수입니다. 수량 단위가 아닙니다.'),
    'other': ('기타 수치', '수치의 종류를 원문 머리글에서 확인해야 합니다.'),
}


def value_category(cell):
    """Classify one evidence cell from its printed column heading and the reader's own quantity kind."""
    heading = compact(''.join(cell.get('col_path') or []))
    kind = cell.get('quantity_kind')
    if kind == 'equipment_service_time':
        return 'annual_operating_hours' if '연간' in heading else 'service_life_hours'
    if kind == 'equipment_coefficient':
        return 'hourly_cost_coefficient'
    if kind == 'work_output':
        return 'work_output'
    if any(c['kind'] == 'selector' for c in cell.get('unit_candidates') or []):
        return 'size_spec'
    return 'other'


def category_info(cell):
    key = value_category(cell)
    note=CATEGORIES[key][1]
    if key=='work_output' and cell.get('document_hash')==PDF_HASH:
        if cell.get('pdf_page')==148 and '시공량(주)' in cell['col_path']:
            note='초화류 식재 일당 시공량 단위는 인쇄 머리글의 주입니다. 양호·보통·불량 조건과 병합 작업조 범위를 함께 검토하세요.'
        if cell.get('pdf_page')==543 and cell.get('code')=='9-5-4':
            note='지하시설물 조사·탐사 표제는 단위 인, m을 함께 표시합니다. 1일 작업량과 직종 인원을 구분하고 산정 조건을 검토하세요.'
    return {'key': key, 'label': CATEGORIES[key][0], 'note': note}


UNIT_KINDS = {'row_unit', 'column_unit', 'output_unit', 'value_percent', 'table_unit_declaration', 'ratio_title'}


def section_review(con, digest, page, code):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='evidence_unit_reviews'").fetchone():
        return []
    out = []
    for row in con.execute('SELECT payload_json,payload_sha256 FROM evidence_unit_reviews '
                           'WHERE document_hash=? AND section_page=? AND code=? ORDER BY review_id DESC',
                           (digest, page, code)):
        p = json.loads(row['payload_json'])
        require(sha(p) == row['payload_sha256'] and (p['document_hash'], p['section_page'], p['code']) == (digest, page, code),
                '원문 단위 검토 기록의 해시 또는 출처가 다릅니다.')
        out.append(p)
    return out


def approve(con, digest, page, code, cells, data):
    cell = next((e for e in cells if e['evidence_id'] == data.get('evidence_id')), None)
    require(cell and data.get('cell_sha256') == sha(cell), '선택한 원문 칸의 위치나 판독값이 달라졌습니다.')
    require(data.get('confirmed') is True, '해당 칸과 단위 출처를 원문에서 확인하세요.')
    who = _text(data.get('reviewer'), '검토자', 100)
    require(who.casefold() not in {'ai', 'auto', 'system', 'gemini', 'exaone', 'claude', 'codex', 'gpt'}, '사람 검토자 이름이 필요합니다.')
    note = _text(data.get('note'), '검토 근거 또는 보류 사유', 1000)
    decision = data.get('decision')
    require(decision in ('confirmed_unit', 'held'), '단위 확인 또는 보류를 선택하세요.')
    option = None
    if decision == 'confirmed_unit':
        i = data.get('option')
        candidates = cell['unit_candidates']
        require(type(i) is int and 0 <= i < len(candidates), '원문에 인쇄된 단위 후보를 선택하세요.')
        option = candidates[i]
        require(option['unit'] and option['kind'] in UNIT_KINDS
                and cell['quantity_kind'] not in ('equipment_coefficient', 'equipment_service_time'),
                '규격 단위, 표의 기준수량 및 장비 계수는 이 칸의 수량 단위로 확인할 수 없습니다.')
    p = {'document_hash': digest, 'section_page': page, 'code': code, 'extractor': EXTRACTOR_VERSION,
         'cell': cell, 'decision': decision, 'option': option, 'reviewer': who, 'note': note, 'reviewed_at': stamp()}
    con.executescript(SCHEMA)
    with con:
        con.execute('INSERT OR IGNORE INTO evidence_unit_reviews(document_hash,section_page,code,payload_json,payload_sha256) '
                    'VALUES (?,?,?,?,?)', (digest, page, code, dumps(p), sha(p)))
    return p


def reviewed_units(con, digest, page, code, cells):
    """A separately approved rule may cite an unambiguous printed quantity declaration."""
    records = {}
    for record in section_review(con, digest, page, code):
        if record['extractor'] == EXTRACTOR_VERSION:
            records.setdefault(sha(record['cell']), record)
    out = []
    for cell in cells:
        review = records.get(sha(cell)) if cell['table_status']=='complete' and cell['unit_source']=='unit_not_printed' else None
        option = (review.get('option') or {}) if review and review['decision']=='confirmed_unit' else {}
        if (option.get('kind')=='table_unit_declaration' and len(cell['column_scope'])==len(cell['physical_rows'])==1
                and [s for s in cell['unit_candidates'] if s['kind'] in UNIT_KINDS]==[option]):
            cell = {**cell, 'unit': option['unit'], 'calculation_status':'ready', 'unit_review_sha256':sha(review)}
        out.append(cell)
    return out


def handle(server, con, path, data):
    digest, page, code = data.get('document_hash', PDF_HASH), data.get('page'), data.get('code')
    require(type(page) is int and isinstance(code, str) and 0 < len(code) <= 10, '원문 쪽과 품셈 번호를 확인하세요.')
    pdf, index_path = version_paths(server, con, digest)
    with open_registered(pdf, digest) as doc, closing(sqlite3.connect(index_path)) as index:
        require(1 <= page <= len(doc), '원문 쪽 범위를 확인하세요.')
        section, ev = build_section(doc, index, digest, page, code)
    cells = [e for e in ev if e['kind'] == 'cell']
    if path == '/api/evidence-unit-review':
        return {'review': approve(con, digest, page, code, cells, data)}
    return {'doc_sha256': digest, 'tables': section['tables'], 'cells': [{**e, 'cell_sha256': sha(e), 'value_category': category_info(e)} for e in cells],
            'notes': [e for e in ev if e['kind'] == 'note'],
            'reviews': section_review(con, digest, page, code)}
