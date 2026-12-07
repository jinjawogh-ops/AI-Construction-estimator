"""TASK-010E/F: candidate official PDFs beside the fixed calculation source.

A candidate is kept by SHA-256 with its kind, publisher, publication/effective dates and version. Two independent
Python text extractions (PyMuPDF and pdfplumber) classify every page; the candidate is compared section by section
with the registered source, separating a page shift from a content change, and the registered rules it touches are
listed for review. Nothing here changes the calculation source (db_engine.PDF_HASH), a registered rule, a saved
design or its workbook. An approval records a reviewed reference only; switching the calculation source is a
separate, approved change. Tables are created on first registration, so an unused database is never altered.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import Counter
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

import fitz

from ai_assist.evidence import EXTRACTOR_VERSION, build_section, page_meta, section_bounds, _edge_lines
from db_engine import PDF_HASH, dumps, stamp
from standard_rules import by_id, has_table, list_rules, require, sha

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_documents (
    doc_id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK(kind IN ('standard','errata','wage','other')),
    publisher TEXT NOT NULL, title TEXT NOT NULL, version TEXT NOT NULL, published_on TEXT NOT NULL, effective_on TEXT NOT NULL,
    page_count INTEGER NOT NULL CHECK(page_count>0), stored_name TEXT NOT NULL, registered_by TEXT NOT NULL, registered_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_document_checks (
    check_id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL REFERENCES source_documents(doc_id),
    kind TEXT NOT NULL CHECK(kind IN ('extraction','comparison')), status TEXT NOT NULL, result_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_document_reviews (
    review_id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL REFERENCES source_documents(doc_id),
    decision TEXT NOT NULL CHECK(decision IN ('approved_for_reference','rejected')), reviewer TEXT NOT NULL, note TEXT NOT NULL,
    check_ids TEXT NOT NULL, reviewed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_calculation_approvals (
    document_hash TEXT NOT NULL REFERENCES documents(sha256), doc_id INTEGER NOT NULL REFERENCES source_documents(doc_id),
    reference_review_id INTEGER NOT NULL REFERENCES source_document_reviews(review_id),
    extractor_version TEXT NOT NULL, reviewer TEXT NOT NULL, note TEXT NOT NULL, activated_at TEXT NOT NULL,
    PRIMARY KEY(document_hash,extractor_version));
CREATE TABLE IF NOT EXISTS source_tool_policies (
    document_hash TEXT NOT NULL REFERENCES documents(sha256), extractor_version TEXT NOT NULL, policy_json TEXT NOT NULL,
    policy_sha256 TEXT NOT NULL, reviewer TEXT NOT NULL, note TEXT NOT NULL, reviewed_at TEXT NOT NULL,
    PRIMARY KEY(document_hash,extractor_version));
CREATE TABLE IF NOT EXISTS source_common_policies (
    document_hash TEXT NOT NULL REFERENCES documents(sha256), kind TEXT NOT NULL CHECK(kind IN ('general','material')), extractor_version TEXT NOT NULL,
    policy_json TEXT NOT NULL, policy_sha256 TEXT NOT NULL, reviewer TEXT NOT NULL, note TEXT NOT NULL, reviewed_at TEXT NOT NULL,
    PRIMARY KEY(document_hash,kind,extractor_version));
"""
for _t in ('source_documents', 'source_document_checks', 'source_document_reviews', 'source_calculation_approvals', 'source_tool_policies', 'source_common_policies'):
    SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_t}_no_update BEFORE UPDATE ON {_t} BEGIN SELECT RAISE(ABORT,'append-only'); END;\n"
               f"CREATE TRIGGER IF NOT EXISTS {_t}_no_delete BEFORE DELETE ON {_t} BEGIN SELECT RAISE(ABORT,'append-only'); END;\n")
KINDS = {'standard': '표준품셈', 'errata': '정오표', 'wage': '노임단가', 'other': '기타 공식 자료'}
HEAD = re.compile(r'^(\d{1,2}-\d{1,2}-\d{1,2})\s+(\S.*)$')
CIRCLED = re.compile(r'^[①-⑳]')
COMMON_SURCHARGE = ('1-4-',)  # 공통부문 1-4 품의 할증: general work-condition surcharges used by every item
SOURCE_REVIEW_VERSION = EXTRACTOR_VERSION + '/document-review-v1'
BASE_STANDARD_APPLICATION = {
    'document_hash': PDF_HASH,
    'edition': '2026년 건설공사 표준품셈',
    'errata': '정오표 1차 반영',
    'effective_from': '2026-01-01',
    'verified_through': '2026-12-31',
    'notice': '국토교통부 공고 제2025-1574호, 2. 적용일시',
    'notice_url': 'https://www.codil.or.kr/filebank/files/202601/helpdesk/BBS_202601021022218410.pdf?atchFileId=FILE_000000000011032&fileSn=0',
    'errata_url': 'https://www.codil.or.kr/filebank/files/202601/helpdesk/FILE_000000000011032_4.PDF?atchFileId=FILE_000000000011032&fileSn=4',
}
STANDARD_DATE_HOLD = '현재 등록된 품셈으로 해당 기준일의 적정성을 확인할 수 없습니다.'
COMPARISON_LABEL = '현재 판본 비교 검토 · 2026년 품셈 공량 재산정'
COMPARISON_OUTPUT_HOLD = '현재 판본 비교 검토는 화면에서 확인할 수 있습니다. 승인 및 Excel 출력은 일반 설계에서 사용할 수 있습니다.'
MATERIAL_ROW_REVIEW_VERSION = SOURCE_REVIEW_VERSION + '/material-row-v2'
# TASK-011C P3: the reviewed 2026 constants (general_conditions, material_engine.GENERAL) and the 공통 sections they were read from
COMMON = {'general': ('1-4-', '공통 일반 할증(1-4)'), 'material': ('1-3-1', '공통 재료 할증(1-3-1)')}


def _tables(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_documents'").fetchone() is not None


def _text(value, label, limit=200):
    require(isinstance(value, str) and value.strip() and len(value) <= limit, f'{label}을(를) 입력하세요.')
    return value.strip()


def _day(value, label):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f'{label}은(는) YYYY-MM-DD 날짜여야 합니다.') from None


def register(con, folder, data, meta, registered_by):
    """Store one candidate PDF. A duplicate, the current source itself or an unreadable file is refused and leaves
    the database and the source folder exactly as they were."""
    require(isinstance(data, (bytes, bytearray)) and bytes(data[:5]) == b'%PDF-', 'PDF 파일이 아닙니다.')
    digest = hashlib.sha256(data).hexdigest()
    require(digest != PDF_HASH, '현재 계산에 쓰는 등록 원문과 같은 파일입니다. 새 버전만 등록합니다.')
    require(isinstance(meta, dict) and meta.get('kind') in KINDS, '문서 종류를 선택하세요.')
    row = {'kind': meta['kind'], 'publisher': _text(meta.get('publisher'), '발행기관'), 'title': _text(meta.get('title'), '문서 제목'),
           'version': _text(meta.get('version'), '버전'), 'published_on': _day(meta.get('published_on'), '발행일'),
           'effective_on': _day(meta.get('effective_on'), '적용일')}
    require(row['published_on'] <= date.today().isoformat(), '발행일은 오늘 이후일 수 없습니다.')
    who = _text(registered_by, '등록자', 100)
    try:
        with fitz.open(stream=bytes(data), filetype='pdf') as doc:
            require(not doc.needs_pass, '암호가 걸린 PDF는 등록하지 않습니다.')
            pages = doc.page_count
    except ValueError:
        raise
    except Exception as ex:  # a damaged file is a refused registration, not a partial one
        raise ValueError(f'PDF를 열 수 없습니다({type(ex).__name__}).') from None
    require(pages > 0, '쪽이 없는 PDF입니다.')
    con.executescript(SCHEMA)
    dup = con.execute('SELECT doc_id FROM source_documents WHERE sha256=?', (digest,)).fetchone()
    require(dup is None, f'같은 파일이 이미 후보 {dup[0] if dup else ""}번으로 등록되어 있습니다.')
    path = Path(folder) / 'sources' / f'{digest}.pdf'
    path.parent.mkdir(parents=True, exist_ok=True)
    created = not path.exists()
    if created:
        path.write_bytes(bytes(data))
    try:
        with con:
            cur = con.execute('INSERT INTO source_documents(sha256,kind,publisher,title,version,published_on,effective_on,page_count,'
                              'stored_name,registered_by,registered_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                              (digest, *row.values(), pages, path.name, who, stamp()))
    except Exception:
        if created:
            path.unlink(missing_ok=True)
        raise
    return cur.lastrowid


def document(con, folder, doc_id):
    require(_tables(con), '등록된 신규 원문 후보가 없습니다.')
    row = con.execute('SELECT * FROM source_documents WHERE doc_id=?', (doc_id,)).fetchone()
    require(row is not None, '없는 원문 후보입니다.')
    try:
        data = (Path(folder) / 'sources' / row['stored_name']).read_bytes()
    except OSError as exc:
        raise ValueError('등록된 후보 PDF 파일을 읽을 수 없습니다.') from exc
    require(hashlib.sha256(data).hexdigest() == row['sha256'], '저장된 원문 파일이 등록 당시와 다릅니다.')
    return dict(row), data


def _norm(text):
    return ''.join(unicodedata.normalize('NFKC', text or '').split())


def calculation_versions(con):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='source_calculation_approvals'").fetchone():
        return []
    return [dict(r) for r in con.execute('SELECT d.doc_id,d.sha256,d.publisher,d.title,d.version,d.effective_on FROM source_documents d '
                                         'JOIN source_calculation_approvals a USING(doc_id) WHERE a.extractor_version=? ORDER BY d.doc_id',
                                         (SOURCE_REVIEW_VERSION,))]


def calculation_version(con, digest):
    found = next((v for v in calculation_versions(con) if v['sha256'] == digest), None)
    require(found is not None, '선택한 원문은 현재 추출기에서 계산 활성화되지 않았습니다.')
    return found


def standard_application(con, data):
    """Determine applicability from the reviewed record for the exact registered hash."""
    digest = data.get('document_hash', PDF_HASH)
    day = data.get('design_date')
    mode = data.get('standard_application_mode', 'design')
    require(mode in ('design', 'comparison'), '품셈 적용 목적이 올바르지 않습니다.')
    try:
        valid_day = date.fromisoformat(day).isoformat() == day
    except (TypeError, ValueError):
        valid_day = False
    if digest == PDF_HASH:
        source = BASE_STANDARD_APPLICATION
    else:
        candidate = next((v for v in calculation_versions(con) if v['sha256'] == digest), {})
        source = {'document_hash': digest, 'edition': candidate.get('title') or '확인되지 않은 원문',
                  'errata': candidate.get('version')}
    start = source.get('effective_from')
    status = 'unverified'
    if valid_day and start:
        if mode == 'comparison' and day < start:
            status = 'comparison'
        elif mode == 'design':
            status = 'applicable' if start <= day <= source['verified_through'] else 'outside_verified_period'
    return {**source, 'design_date': day, 'mode': mode, 'status': status,
            'message': COMPARISON_LABEL if status == 'comparison' else '' if status == 'applicable' else STANDARD_DATE_HOLD}


def version_paths(server, con, document_hash):
    if document_hash == PDF_HASH:
        return server.pdf, server.index
    row = calculation_version(con, document_hash)
    return candidate_paths(server, con, row['doc_id'])[1:]


def candidate_paths(server, con, doc_id):
    """The source is immutable by hash. Each candidate owns its own local index."""
    from pdf_source import index
    row, blob = document(con, server.data, doc_id)
    pdf = server.data / 'sources' / row['stored_name']
    idx = server.data / 'sources' / f"{row['sha256']}.index.sqlite"
    with fitz.open(stream=blob, filetype='pdf') as doc, closing(sqlite3.connect(idx)) as db:
        index(doc, db, row['sha256'], first_page=58 if len(doc)>100 else 0)
    return row, pdf, idx


def validate_rule_evidence(doc, index, spec, payload):
    """Only source layouts with independently confirmed positional cells can be registered."""
    import pdfplumber
    from io import BytesIO
    required = ('manual_pipe_crew', 'plant_pipe_scope', 'plant_valve_tables', 'plant_pump_tables', 'misc_steel', 'dash_not_counted')
    require(not set(spec).intersection(required), '이 계산 유형은 개정 원문에서 별도 검증이 필요한 고정 원문 규칙입니다.')
    sec, evidence = build_section(doc, index, payload['document_hash'], spec['page'], spec['code'])
    require(sec['tables'] and all(t['status'] == 'complete' for t in sec['tables']), '행·열 구조가 완전하게 확인되지 않은 표입니다.')
    require(all(_division(doc, p) == spec['division']+'부문' for p in sec['pages']), '연속 쪽의 부문을 확인할 수 없습니다.')
    cells = [e for e in evidence if e['kind'] == 'cell']
    if spec['division']=='기계설비' and spec['code']=='5-1-1' and spec.get('table')==1 and 'row_scope' in spec:
        # The split valve table has separate left/right row labels; the general extractor omits a worker column.
        from standard_pipe_layout import valve_cells
        table = next(t for t in sec['tables'] if t['table_no']==1)
        cells=valve_cells(doc,table)
    require(cells, '원문 위치가 있는 표 셀을 확인하지 못했습니다.')
    with pdfplumber.open(BytesIO(doc.tobytes())) as independent:
        for e in cells:
            page = independent.pages[e['pdf_page']-1]
            require(e['bbox'] and e['row_path'] and e['col_path'] and e['unit'], '표의 행·열·단위·위치 근거가 빠졌습니다.')
            a = _norm(e.get('raw') or e['value'])
            b = _norm(page.crop(tuple(e['bbox']), strict=False).extract_text())
            require(a and a == b, f"독립 추출의 셀 위치·값이 다릅니다: {e['evidence_id']}")
    # Match what the calculation will use to the independently checked coordinates, not by numeric value alone.
    for key,used in payload['evidence'].items():
        if used['kind']!='cell' or used['pdf_page'] not in sec['pages']:
            continue  # base installation cells were checked when that rule was approved
        def labels(parts):
            return tuple(_norm(x).removesuffix('(인)').removesuffix('(대)') for x in parts)
        candidates = [e for e in cells if (e['pdf_page'],e['value'],e['unit'])==(used['pdf_page'],used['value'],used['unit'])
                      and labels(e['row_path'])==labels(used['row_path']) and labels(e['col_path'])==labels(used['col_path'])]
        require(len(candidates)==1, f'같은 값의 행·열을 하나로 대조할 수 없습니다: {key}')
        bbox=candidates[0]['bbox']
        require(not used.get('bbox') or all(abs(a-b)<0.25 for a,b in zip(used['bbox'],bbox)),f'계산 셀의 실제 위치가 다릅니다: {key}')
        used['bbox']=bbox
    payload['candidate_evidence'] = {'extractor': SOURCE_REVIEW_VERSION, 'excerpt_sha256': sec['excerpt_sha256']}


def _division(doc, page):
    def own(p):
        if 1 <= p <= len(doc):
            return next((s for s in _edge_lines(doc[p-1]) if s.endswith('부문')), None)
    local = own(page)
    if local:
        return local
    before = next((d for n in range(page-1,page-4,-1) if (d:=own(n))),None)
    after = next((d for n in range(page+1,page+4) if (d:=own(n))),None)
    return before if before == after else None


def _reference(con, row):
    expected = row['sha256']
    require(row['kind'] == 'standard', '계산 기준은 표준품셈 전체 문서만 지원합니다.')
    review = con.execute('SELECT * FROM source_document_reviews WHERE doc_id=? ORDER BY review_id DESC LIMIT 1', (row['doc_id'],)).fetchone()
    require(review and review['decision'] == 'approved_for_reference', '신규 원문의 참고 승인을 먼저 완료하세요.')
    checks = [con.execute('SELECT * FROM source_document_checks WHERE doc_id=? AND check_id=?', (row['doc_id'], i)).fetchone()
              for i in json.loads(review['check_ids'])]
    parsed = {c['kind']: json.loads(c['result_json']) for c in checks if c}
    ext = parsed.get('extraction', {})
    require(ext.get('sha256') == expected and ext.get('extractor') == SOURCE_REVIEW_VERSION and
            parsed.get('comparison', {}).get('candidate_sha256') == expected,
            '현재 추출기로 이중 추출·비교를 다시 실행하고 참고 승인하세요.')
    return review, ext


def _checked_pages(extraction, pages):
    checked = {p['pdf_page'] for p in extraction['pages'] if p['status'] in ('match', 'minor_difference')}
    require(set(pages) <= checked, '규칙 근거의 모든 쪽이 현재 이중 추출 검사를 통과해야 합니다.')


def activate(con, row, reviewer, note):
    reference, _ = _reference(con, row)
    require(not any(v['sha256']==row['sha256'] for v in calculation_versions(con)), '이 버전은 이미 계산에 사용할 수 있습니다.')
    require(any(by_id(con,r['rule_id'])[1].get('candidate_evidence',{}).get('extractor')==SOURCE_REVIEW_VERSION
                for r in list_rules(con,row['sha256'])), '현재 원문에서 개별 근거를 대조한 승인 규칙이 필요합니다.')
    with con:
        con.execute('INSERT INTO source_calculation_approvals VALUES (?,?,?,?,?,?,?)',
                    (row['sha256'], row['doc_id'], reference['review_id'], SOURCE_REVIEW_VERSION,
                     _text(reviewer,'계산 활성화 검토자',100), _text(note,'계산 활성화 근거',1000), stamp()))


def tool_policy(con, digest):
    row = con.execute('SELECT policy_json,policy_sha256 FROM source_tool_policies WHERE document_hash=? AND extractor_version=?', (digest,SOURCE_REVIEW_VERSION)).fetchone()
    if row is None:
        return None
    policy = json.loads(row['policy_json'])
    require(sha(policy) == row['policy_sha256'] and policy['document_hash'] == digest and policy['extractor'] == SOURCE_REVIEW_VERSION,
            '현재 공구손료 정책의 무결성 또는 추출기 버전을 다시 확인하세요.')
    return policy


def common_policy(con, digest, kind):
    """The approved per-version policy, or None. A missing policy blocks the calculation; 2026 values are never assumed."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='source_common_policies'").fetchone():
        return None
    version = MATERIAL_ROW_REVIEW_VERSION if kind == 'material' else SOURCE_REVIEW_VERSION
    row = con.execute('SELECT policy_json,policy_sha256 FROM source_common_policies WHERE document_hash=? AND kind=? AND extractor_version=?',
                      (digest, kind, version)).fetchone()
    if row is None and kind=='material':
        version = SOURCE_REVIEW_VERSION
        row = con.execute('SELECT policy_json,policy_sha256 FROM source_common_policies WHERE document_hash=? AND kind=? AND extractor_version=?',
                          (digest, kind, version)).fetchone()
    if row is None:
        return None
    policy = json.loads(row['policy_json'])
    require(sha(policy) == row['policy_sha256'] and policy['document_hash'] == digest and policy['kind'] == kind
            and policy['extractor'] == version and policy['basis_hash'] == PDF_HASH,
            f'{COMMON[kind][1]} 정책의 무결성 또는 추출기 버전을 다시 확인하세요.')
    if kind=='material' and version==SOURCE_REVIEW_VERSION and policy.get('changes'):
        return None  # Old changed policies did not check all rows hidden by the redaction mask.
    return policy


def _grids(doc, pno):
    return [[[' '.join(unicodedata.normalize('NFKC', c or '').split()) for c in row] for row in t.extract()] for t in doc[pno - 1].find_tables().tables]


def preview_common(base_pdf, pdf, digest, kind, review_changes=False):
    """Build an approval proof for matching passages or supported scalar rate changes."""
    require(kind in COMMON, '일반 할증(general) 또는 재료 할증(material) 정책만 지원합니다.')
    require(digest != PDF_HASH, '2026 원문은 내장 검토 규칙을 그대로 씁니다.')
    prefix, label = COMMON[kind]
    with fitz.open(base_pdf) as old, fitz.open(pdf) as new:
        rows = compare_docs(old, new)
        hit = [r for r in rows if (r['division'] or '').startswith('공통') and (r['code'].startswith(prefix) if prefix.endswith('-') else r['code'] == prefix)]
        require(hit and all(r.get('old_pages') for r in hit), f'{label} 구역을 2026 원문과 대응하지 못했습니다.')
        bad = [r for r in hit if r['status'] not in ('same', 'moved')]
        require(not bad or review_changes is True and all(r['status']=='changed' for r in bad), f'{label}이 2026 원문과 다릅니다: ' + ', '.join(f"{r['code']} {r['status']}" for r in bad)
                + '. 바뀐 표·주석을 계산하는 처리기가 검증되지 않아 정책을 만들지 않습니다(계산 차단).')
        page_map = {}
        for r in hit:
            require(len(r['old_pages']) == len(r['new_pages']), f"{r['code']}의 쪽 수가 달라 근거 쪽을 대응할 수 없습니다.")
            for o, n in zip(r['old_pages'], r['new_pages']):
                require(page_map.setdefault(str(o), n) == n, f'PDF {o}쪽의 새 쪽 대응이 하나가 아닙니다.')
        # TASK-011D: same text is not enough. Every table on those pages must keep its rows, columns and cell contents (units, headers)
        bad_tables = sorted(int(o) for o, n in page_map.items() if _grids(old, int(o)) != _grids(new, n))
        values,changes={},[]
        if bad and review_changes is True:
            from common_policy_changes import policy_values
            values,changes=policy_values(old,new,page_map,kind,hit)
        else:
            require(not bad_tables, f'{label}의 표 구조(행·열·셀 대응)가 2026 원문과 다릅니다: 2026 PDF {bad_tables}쪽. 정책을 만들지 않습니다(계산 차단).')
    policy = {'document_hash': digest, 'kind': kind, 'extractor': SOURCE_REVIEW_VERSION, 'basis_hash': PDF_HASH,
              'basis': '2026 정오표 1차 원문의 같은 구역과 본문·주석 글자 단위 동일, 해당 쪽 모든 표의 행·열·셀 대응 동일(쪽 이동만 허용). 다른 버전의 값은 쓰지 않음.',
              'sections': [{k: r.get(k) for k in ('code', 'title', 'status', 'old_pages', 'new_pages')} for r in hit], 'page_map': page_map}
    if changes:
        policy.update(values=values,changes=changes,basis='검증된 기존 처리기의 동일 구간·조건·주석을 유지한 개정 요율. 근거 쪽·표·행·열은 changes에 기록.')
        if kind=='material':
            policy['extractor'] = MATERIAL_ROW_REVIEW_VERSION
    return policy, sha(policy)


def preview_tools(pdf, idx, digest, page):
    from standard_rules import open_registered
    require(type(page) is int and page > 0, '공통 공구손료의 PDF 쪽을 입력하세요.')
    with open_registered(pdf, digest) as doc, closing(sqlite3.connect(idx)) as index:
        require(index.execute("SELECT 1 FROM headings WHERE page=? AND code='1-2-6'",(page,)).fetchone(), '공통 1-2-6 제목 위치가 다릅니다.')
        _, bounds = section_bounds(doc, index, page, '1-2-6')
        require(_division(doc, page) == '공통부문', '공통부문 1-2-6 위치가 아닙니다.')
        text = ' '.join(doc[p-1].get_text(sort=True,clip=rect) for p,rect in bounds)
    normalized = _norm(text)
    # Limit this path to the same labor-basis condition. A changed base requires its own processor.
    matches = re.findall(r'인력품\(노임할증과작업시간증가에의하지않은품할증제외\)의(\d+(?:\.\d+)?)%까지계상', normalized)
    require(len(matches)==1 and 0 < Decimal(matches[0]) <= 3, '기존 인력품 기준과 3% 이내 상한을 하나로 확인할 수 없습니다.')
    policy = {'document_hash':digest,'extractor':SOURCE_REVIEW_VERSION,'rate_cap':matches[0],
              'pages':[p for p,_ in bounds],'source':text.strip()}
    return policy, sha(policy)


def _save(con, doc_id, kind, status, result):
    with con:
        return con.execute('INSERT INTO source_document_checks(doc_id,kind,status,result_json,created_at) VALUES (?,?,?,?,?)',
                           (doc_id, kind, status, dumps(result), stamp())).lastrowid


def extraction_check(con, folder, doc_id, first=1, last=None):
    """Classify pages by comparing two independent extractions (character multisets, so a different reading order
    of the same table is not a mismatch). PDF page and printed page are kept apart."""
    import pdfplumber
    import io
    import pdf_comparison as pdf_compare
    row, data = document(con, folder, doc_id)
    last = row['page_count'] if last is None else last
    require(type(first) is int and type(last) is int and 1 <= first <= last <= row['page_count'], '검사할 PDF 쪽 범위가 올바르지 않습니다.')
    pages, counts = [], Counter()
    with fitz.open(stream=data, filetype='pdf') as doc, pdfplumber.open(io.BytesIO(data)) as plumb:
        for pno in range(first, last + 1):
            item = {'pdf_page': pno}
            try:
                a = _norm(doc[pno - 1].get_text())
                b = _norm(plumb.pages[pno - 1].extract_text() or '')
                meta = page_meta(doc, pno)
                primary = doc[pno-1].find_tables().tables
                structure = Counter(d['kind'] for i,t in enumerate(primary,1) for d in
                                    pdf_compare.compare_grids(t.extract(),pdf_compare.plumber_table(plumb.pages[pno-1],t.bbox),f't{i}'))
                item.update(printed_page=meta['printed_page'], division=_division(doc,pno),
                            headings=[m.group(1) for line in doc[pno - 1].get_text().splitlines() if (m := HEAD.match(line.strip()))],
                            tables=len(primary),table_differences=dict(structure))
                if not a and not b:
                    item['status'] = 'empty'
                elif not a or not b:
                    item['status'] = 'incomplete'
                else:
                    ca, cb = Counter(a), Counter(b)
                    off = sum(((ca - cb) + (cb - ca)).values()) / max(len(a), len(b))
                    item.update(status='match' if off == 0 else 'minor_difference' if off <= 0.01 else 'mismatch', difference=round(off, 4))
            except Exception as ex:  # one unreadable page is reported, the others are still checked
                item.update(status='failed', error=type(ex).__name__)
            counts[item['status']] += 1
            pages.append(item)
    status = ('extraction_failed' if counts['failed'] else 'review_required' if counts['mismatch'] or counts['incomplete'] else 'candidate_ok')
    result = {'doc_id': doc_id, 'sha256': row['sha256'], 'extractor':SOURCE_REVIEW_VERSION,'first': first, 'last': last, 'counts': dict(counts), 'status': status,
              'review_pages': [p['pdf_page'] for p in pages if p['status'] in ('mismatch', 'incomplete', 'failed')],
              'table_pages': [p['pdf_page'] for p in pages if p.get('tables')], 'pages': pages}
    result['check_id'] = _save(con, doc_id, 'extraction', status, result)
    return result


def sections(doc):
    """{(division, code, n): section} with the text between one heading and the next, page furniture removed."""
    out, current, seen = {}, None, Counter()
    for pno in range(1, len(doc) + 1):
        for line in (x.strip() for x in doc[pno - 1].get_text(sort=True).splitlines()):
            if (not line or '··' in line or re.fullmatch(r'\d{1,4}', line) or line.endswith('부문')  # '··': table-of-contents leaders
                    or re.fullmatch(r'제\d+장\s*\S.*', line) and len(line) < 20):
                continue
            m = HEAD.match(line)
            if m:
                key = (_division(doc,pno), m.group(1))
                seen[key] += 1
                current = out[(*key, seen[key])] = {'division': key[0], 'code': m.group(1), 'title': m.group(2),
                                                    'pages': [pno], 'lines': []}
                continue
            if current:
                current['lines'].append(line)
                if current['pages'][-1] != pno:
                    current['pages'].append(pno)
    for s in out.values():
        s['core_title'] = re.sub(r"\s*\(\s*['‘’]?\d{2}.*\)\s*$", '', s['title']).strip()
        s['text'] = '\n'.join(' '.join(unicodedata.normalize('NFKC',line).split()) for line in s['lines'])
        s['numbers'] = Counter(re.findall(r'\d+(?:\.\d+)?', ' '.join(s['lines'])))
        s['notes'] = [ln for ln in s['lines'] if CIRCLED.match(ln)]
    return out


def compare_docs(old, new):
    """Every section of the registered source against the candidate: same / moved (pages only) / changed / removed / added."""
    a, b = sections(old), sections(new)
    by_title = {}
    for k, s in b.items():
        by_title.setdefault((s['division'], s['code'], s['core_title']), []).append(k)
    used, rows = set(), []
    for k, s in a.items():
        matches = [x for x in by_title.get((s['division'],s['code'],s['core_title']),[]) if x not in used]
        match = matches[0] if len(matches)==1 else k if k in b and len(matches) != 0 else None
        if match is None and k in b and len([x for x in b if x[:2]==k[:2]])==1 and len([x for x in a if x[:2]==k[:2]])==1:
            match=k  # a single unambiguous code can have a renamed title
        if match is None or match in used:
            rows.append({'status': 'removed', 'division': s['division'], 'code': s['code'], 'title': s['title'], 'old_pages': s['pages']})
            continue
        used.add(match)
        t = b[match]
        row = {'division': s['division'], 'code': s['code'], 'title': t['title'], 'old_pages': s['pages'], 'new_pages': t['pages']}
        if s['text'] == t['text'] and s['title'] == t['title']:
            row['status'] = 'same' if s['pages'] == t['pages'] else 'moved'
        else:
            row.update(status='changed', numbers_removed=sorted((s['numbers'] - t['numbers']).elements()),
                       numbers_added=sorted((t['numbers'] - s['numbers']).elements()),
                       notes_removed=[x for x in s['notes'] if x not in t['notes']], notes_added=[x for x in t['notes'] if x not in s['notes']])
        if s['title'] != t['title']:
            row['old_title'] = s['title']
        rows.append(row)
    rows += [{'status': 'added', 'division': s['division'], 'code': s['code'], 'title': s['title'], 'new_pages': s['pages']}
             for k, s in b.items() if k not in used]
    return rows


def _section_of(rows, code, pages):
    """The compared old section a registered rule was built from (same code, overlapping PDF pages)."""
    hits = [r for r in rows if r['code'] == code and set(r.get('old_pages') or []) & set(pages)]
    return hits[0] if len(hits) == 1 else None


def impact(con, rows, base_hash=PDF_HASH, partial=False):
    """Registered rules, the 13-1-1 source mapping and the built-in reviewed standards touched by the differences."""
    common = [r for r in rows if r['status'] != 'same' and (r['division'] or '').startswith('공통') and r['code'].startswith(COMMON_SURCHARGE)]
    changed = [r['code'] for r in common if r['status']!='moved']
    moved = [r['code'] for r in common if r['status']=='moved']
    out = []

    def state(code, pages, label):
        s = _section_of(rows, code, pages)
        if s is None:
            if partial:
                return 'unchanged', []
            return 'needs_review', [f'{label} {code}: 비교 결과에서 원문 구역을 하나로 대응하지 못함']
        if s['status'] == 'same':
            return 'unchanged', []
        if s['status'] == 'moved':
            return 'page_shift', [f"{label} {code}: 내용 동일, PDF 쪽 {s['old_pages']} → {s['new_pages']} (근거 쪽 재대응 필요)"]
        return 'needs_review', [f"{label} {code}: {'원문에서 삭제됨' if s['status'] == 'removed' else '표·수치·주석 변경'}"]
    rules = [by_id(con, r['rule_id']) for r in list_rules(con, base_hash)] if has_table(con) else []
    latest = {}
    for row, p in rules:
        latest[p['rule_key']] = (row, p)
    order = {'unchanged': 0, 'page_shift': 1, 'needs_review': 2}
    tool = tool_policy(con,base_hash) if base_hash!=PDF_HASH else {'pages':[70]}
    tool_state, tool_reasons = state('1-2-6',tool['pages'],'공통 공구손료') if tool else ('unchanged',[])
    for row, p in latest.values():
        st, why = state(p['code'], p['pages'], '규칙 원문')
        if p['base_rule']:
            base = latest.get(p['base_rule']['rule_key'])
            bst, bwhy = state(base[1]['code'], base[1]['pages'], '기준 설치 규칙') if base else ('needs_review', ['기준 설치 규칙 없음'])
            st, why = max(st, bst, key=order.get), why + bwhy
        if changed:
            st, why = 'needs_review', why + [f"공통 할증 {', '.join(changed)} 변경: 일반 할증 적용 재검토"]
        if moved:
            st, why = max(st,'page_shift',key=order.get), why + [f"공통 할증 {', '.join(moved)} 쪽 이동: 근거 쪽 재대응 필요"]
        if tool_reasons:
            st, why = max(st, tool_state, key=order.get), why + tool_reasons
        out.append({'rule_id': row['rule_id'], 'rule_key': p['rule_key'], 'title': p['title'], 'state': st, 'reasons': why})
    if base_hash==PDF_HASH:
        for code, page, label in (('2-7-2', 103, '내장 검증 품셈'), ('2-7-3', 104, '내장 검증 품셈'), ('4-1-4', 978, '내장 검증 품셈'),
                                  ('13-1-1', 785, '플랜트 배관 원문 매핑')):
            st, why = state(code, [page], label)
            out.append({'rule_id': None, 'rule_key': f'{label}:{code}', 'title': label, 'state': st, 'reasons': why})
    return [row for row in out if row['state']!='unchanged'] if partial else out


def page_changes(old, new, sections):
    """Compare cell order at corresponding page positions; section moves retain their own mapping."""
    if len(old)!=len(new) or any(s['status']=='moved' for s in sections):
        return [{'old_page':p,'new_page':None,'tables':[], 'state':'section_review'}
                for p in sorted({p for s in sections if s['status']!='same' for p in s.get('old_pages',[])})]
    changes=[]
    for i,(before,after) in enumerate(zip(old,new),1):
        # Ordered positions identify moved text that a list of numbers or section text would miss.
        def positions(page):
            words=[(tuple(round(v,1) for v in w[:4]),_norm(w[4])) for w in page.get_text('words')]
            return words, [d['items'] for d in page.get_drawings()]
        old_position, new_position = positions(before), positions(after)
        if old_position == new_position:
            continue
        a=[t.extract() for t in before.find_tables().tables]
        b=[t.extract() for t in after.find_tables().tables]
        tables=[n+1 for n in range(max(len(a),len(b))) if n>=len(a) or n>=len(b) or a[n]!=b[n]]
        def content(page):
            return Counter(_norm(w[4]) for w in page.get_text('words'))
        state = ('page_content_changed' if content(before) != content(after) else
                 'table_cells_changed' if tables and old_position[0] != new_position[0] else 'page_position_changed')
        changes.append({'old_page':i,'new_page':i,'tables':tables,'state':state})
    return changes


def page_impact(con, base_hash, changes, section_differences):
    pages={r['old_page'] for r in changes}
    out=[]
    def add(kind, title, refs):
        touched=sorted(pages.intersection(refs))
        if touched:
            out.append({'kind':kind,'title':title,'pages':touched,'state':'needs_review'})
    present={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'pdf_verifications' in present:
        for r in con.execute('SELECT verification_id,pdf_page FROM pdf_verifications WHERE document_hash=?',(base_hash,)):
            add('stored_reading',f"저장 판독 #{r['verification_id']}",[r['pdf_page']])
    if 'equipment_profiles' in present:
        from equipment_profiles import unpack
        for r in con.execute('SELECT * FROM equipment_profiles'):
            p=unpack(r)
            add('equipment_profile',f"{p['key']} r{p['revision']}",
                [page for x in p['sources'] if x['sha256']==base_hash for page in (x['page'],x.get('operator_page')) if page])
    if 'plant_table_reviews' in present:
        for r in con.execute('SELECT review_id,payload_json FROM plant_table_reviews WHERE document_hash=?',(base_hash,)):
            add('continuation_review',f"13-1-1 연속 표 검토 #{r['review_id']}",json.loads(r['payload_json'])['pages'])
    if 'plant_continuation_reviews' in present:
        for r in con.execute('SELECT review_id,payload_json FROM plant_continuation_reviews WHERE document_hash=?',(base_hash,)):
            add('continuation_review',f"13-1-1 연속 표 사용자 의견 #{r['review_id']}",json.loads(r['payload_json'])['pages'])
    if 'evidence_unit_reviews' in present:
        for r in con.execute('SELECT review_id,payload_json FROM evidence_unit_reviews WHERE document_hash=?',(base_hash,)):
            add('unit_review',f"원문 단위 검토 #{r['review_id']}",[json.loads(r['payload_json'])['cell']['pdf_page']])
    for r in list_rules(con,base_hash) if has_table(con) else []:
        _,rule=by_id(con,r['rule_id'])
        add('registered_rule',f"{rule['title']} r{r['revision']}",rule['pages'])
    for r in con.execute('SELECT c.record_id,s.title,s.start_page FROM calculation_records c JOIN standard_sections s USING(section_id) '
                         'WHERE document_hash=?',(base_hash,)):
        add('calculation_basis',r['title'],[r['start_page']])
    for kind,(prefix,title) in COMMON.items():
        sect={p for s in section_differences if (s['division'] or '').startswith('공통') and s['code'].startswith(prefix)
              for p in s.get('old_pages',[])}
        current=common_policy(con,base_hash,kind) if base_hash!=PDF_HASH else None
        if current:
            sect.update(int(p) for p in current.get('page_map',{}).values())
        add('common_policy',title,sect)
    tool=tool_policy(con,base_hash) if base_hash!=PDF_HASH else {'pages':[70]}
    if tool:
        add('common_policy','공통 공구손료(1-2-6)',tool['pages'])
    return out


def compare(con, folder, doc_id, registered_pdf, base_hash=PDF_HASH):
    row, data = document(con, folder, doc_id)
    base = Path(registered_pdf).read_bytes()
    require(hashlib.sha256(base).hexdigest() == base_hash and row['sha256']!=base_hash, '비교할 원문 해시가 같거나 파일이 등록 원문과 다릅니다.')
    with fitz.open(stream=base, filetype='pdf') as old, fitz.open(stream=data, filetype='pdf') as new:
        rows = compare_docs(old, new)
        # A separately issued errata booklet must not imply deletion of the untouched full standard.
        booklet = row['kind']=='errata' and len(new) < len(old)//2
        if booklet:
            rows = [r for r in rows if r['status'] == 'changed' and r.get('old_pages') and r.get('new_pages')]
            changed_pages = [{'old_page':p,'new_page':None,'tables':[], 'state':'section_review'}
                             for p in sorted({p for r in rows for p in r['old_pages']})]
        else:
            changed_pages=page_changes(old,new,rows)
    counts = Counter(r['status'] for r in rows)
    affected = impact(con, rows, base_hash, partial=booklet)
    result = {'doc_id': doc_id, 'base_sha256': base_hash, 'candidate_sha256': row['sha256'], 'counts': dict(counts),
              'differences': [r for r in rows if r['status'] != 'same'], 'impact': affected,
              'page_changes':changed_pages,'page_impact':page_impact(con,base_hash,changed_pages,rows),
              'applied': False, 'standalone_errata_review': booklet,
              'note': ('별도 정오표의 해당 품셈과 본문의 정정 전·후 내용을 직접 대조하세요. 정오표에 없는 구역은 삭제로 판정하지 않습니다.'
                       if booklet else '비교 결과는 검토용입니다. 계산 원문·등록 규칙·저장 설계는 그대로입니다.')}
    status = ('review_required' if booklet else
              'differences_found' if changed_pages or len(counts) > 1 or 'same' not in counts else 'no_difference')
    result['check_id'] = _save(con, doc_id, 'comparison', status, result)
    return result


def prepare_ai(server, con, doc_id, page):
    """Preview of an independent Gemini page reading for a candidate page. Nothing is sent: a candidate is not an
    approved source, so its request is never released from here."""
    import ui_manage
    from ai_assist.gemini import GeminiProvider
    from pdf_verify import READ_PROMPT, READ_SCHEMA, media_parts, page_png, preview_body
    row, data = document(con, server.data, doc_id)
    require(type(page) is int and 1 <= page <= row['page_count'], '판독할 PDF 쪽을 지정하세요.')
    s = ui_manage.ai_choice(server)
    model = s['model'] if s['provider'] == 'gemini' else ui_manage.DEFAULT_GEMINI

    def refuse(*_args, **_kw):
        raise ValueError('신규 원문 후보의 판독 요청은 전송하지 않습니다.')
    provider = GeminiProvider(model, key_source=lambda: '', transport=refuse)
    with fitz.open(stream=data, filetype='pdf') as doc:
        image = page_png(doc, page)
    body = provider.body_for(media_parts('image', image), schema=READ_SCHEMA, max_tokens=32768)
    wire, digest = provider.approval_wire({'url': provider.url, 'body': body})
    return {'doc_id': doc_id, 'page': page, 'candidate_sha256': row['sha256'], 'model': model, 'request_sha256': digest,
            'body_bytes': len(wire), 'body_preview': preview_body(body), 'media_sha256': hashlib.sha256(image).hexdigest(),
            'prompt': READ_PROMPT, 'send_enabled': False,
            'not_sent': '신규 원문 후보는 사용자 승인 전 외부로 보내지 않습니다. 승인 후 원문 독립 검증 화면의 전송 절차를 따릅니다.'}


def review(con, doc_id, decision, reviewer, note):
    """Append a decision. Approval needs both checks; it never switches the calculation source."""
    require(_tables(con) and con.execute('SELECT 1 FROM source_documents WHERE doc_id=?', (doc_id,)).fetchone(), '없는 원문 후보입니다.')
    require(decision in ('approved_for_reference', 'rejected'), '검토 결정을 선택하세요.')
    checks = {r['kind']: r for r in con.execute('SELECT * FROM source_document_checks WHERE doc_id=? ORDER BY check_id', (doc_id,))}
    if decision == 'approved_for_reference':
        require(set(checks) == {'extraction', 'comparison'}, 'Python 이중 추출 검사와 현재 원문 비교를 먼저 실행하세요.')
        require(checks['extraction']['status'] != 'extraction_failed', '추출 실패 쪽이 있는 원문은 승인하지 않습니다.')
    with con:
        con.execute('INSERT INTO source_document_reviews(doc_id,decision,reviewer,note,check_ids,reviewed_at) VALUES (?,?,?,?,?,?)',
                    (doc_id, decision, _text(reviewer, '검토자', 100), _text(note, '검토 근거', 1000),
                     json.dumps(sorted(r['check_id'] for r in checks.values())), stamp()))
    return {'doc_id': doc_id, 'decision': decision, 'calculation_source': PDF_HASH,
            'message': '검토 기록만 남겼습니다. 계산 활성화는 별도 승인이 필요합니다.'}


def overview(con):
    if not _tables(con):
        return {'documents': [], 'calculation_source': PDF_HASH}
    from equipment_source_review import attachment_record, publisher_verification
    docs = []
    for row in con.execute('SELECT * FROM source_documents ORDER BY doc_id DESC'):
        checks = {c['kind']: {'check_id': c['check_id'], 'status': c['status'], 'created_at': c['created_at'],
                              'result': json.loads(c['result_json'])}
                  for c in con.execute('SELECT * FROM source_document_checks WHERE doc_id=? ORDER BY check_id', (row['doc_id'],))}
        reviews = [dict(r) for r in con.execute('SELECT decision,reviewer,note,reviewed_at FROM source_document_reviews WHERE doc_id=? ORDER BY review_id', (row['doc_id'],))]
        verification=attachment_record(con,row['doc_id']) if row['kind']=='other' else None
        docs.append({**dict(row), 'checks': checks, 'reviews': reviews, 'publisher_verification': verification or publisher_verification(row['sha256']),
                     'used_for_calculation': any(v['doc_id']==row['doc_id'] for v in calculation_versions(con))})
    return {'documents': docs, 'calculation_source': PDF_HASH}


def handle(server, con, path, data):
    if path == '/api/source-docs':
        return overview(con)
    if path == '/api/source-register':
        import base64
        raw = data.get('file')
        require(isinstance(raw, str) and raw, 'PDF 파일을 선택하세요.')
        blob = base64.b64decode(raw, validate=True)
        require(len(blob) <= 60_000_000, 'PDF 파일이 너무 큽니다.')
        doc_id = register(con, server.data, blob, data.get('meta') or {}, data.get('registered_by'))
        return {'doc_id': doc_id, **overview(con)}
    doc_id = data.get('doc_id')
    require(type(doc_id) is int, '원문 후보를 선택하세요.')
    if path == '/api/source-extract':
        return extraction_check(con, server.data, doc_id, data.get('first', 1), data.get('last'))
    if path == '/api/source-compare':
        digest=data.get('base_sha256',PDF_HASH)
        pdf,_=version_paths(server,con,digest)
        return compare(con, server.data, doc_id, pdf,digest)
    if path == '/api/source-ai-prepare':
        return prepare_ai(server, con, doc_id, data.get('page'))
    if path == '/api/source-review':
        return review(con, doc_id, data.get('decision'), data.get('reviewer'), data.get('note'))
    if path in ('/api/source-rule-preview','/api/source-rule-approve','/api/source-activate','/api/source-tool-preview','/api/source-tool-approve',
                '/api/source-common-preview','/api/source-common-approve'):
        from standard_rules import approve, preview
        row, pdf, idx = candidate_paths(server, con, doc_id)
        con.executescript(SCHEMA)  # additive migration for databases with previously registered candidates
        _, extraction = _reference(con, row)
        digest = row['sha256']
        if path == '/api/source-activate':
            activate(con,row,data.get('reviewer'),data.get('note'))
            return overview(con)
        if path in ('/api/source-common-preview','/api/source-common-approve'):  # TASK-011C P3
            kind = data.get('kind')
            policy, confirm = preview_common(server.pdf, pdf, digest, kind, data.get('review_changes') is True)
            _checked_pages(extraction, sorted(set(policy['page_map'].values())))
            if path == '/api/source-common-preview':
                return {'policy': policy, 'confirm_sha256': confirm}
            require(data.get('confirm_sha256') == confirm, '확인한 공통 할증 근거 해시가 다릅니다.')
            if policy.get('changes'):
                require(data.get('values')==policy['values'],'등록한 요율이 확인한 원문 값과 다릅니다.')
            require(common_policy(con, digest, kind) is None, f'이 버전의 {COMMON[kind][1]} 정책이 이미 승인됐습니다.')
            with con:
                con.execute('INSERT OR IGNORE INTO documents VALUES (?,?,?,?,?,?,?,?)',
                            (digest,row['title'],row['version'],str(pdf.resolve()),'',row['page_count'],'unverified',stamp()))
                con.execute('INSERT INTO source_common_policies VALUES (?,?,?,?,?,?,?,?)',
                            (digest,kind,policy['extractor'],dumps(policy),confirm,_text(data.get('reviewer'),'검토자',100),_text(data.get('note'),'검토 근거',1000),stamp()))
            return {'approved': True}
        if path in ('/api/source-tool-preview','/api/source-tool-approve'):
            policy, confirm = preview_tools(pdf,idx,digest,data.get('page'))
            _checked_pages(extraction,policy['pages'])
            if path == '/api/source-tool-preview':
                return {'policy':policy,'confirm_sha256':confirm}
            require(data.get('confirm_sha256') == confirm, '확인한 공통 공구손료 근거 해시가 다릅니다.')
            require(tool_policy(con,digest) is None, '이 버전의 공통 공구손료 검토가 이미 등록됐습니다.')
            with con:
                con.execute('INSERT OR IGNORE INTO documents VALUES (?,?,?,?,?,?,?,?)',
                            (digest,row['title'],row['version'],str(pdf.resolve()),'',row['page_count'],'unverified',stamp()))
                con.execute('INSERT INTO source_tool_policies VALUES (?,?,?,?,?,?,?)',
                            (digest,SOURCE_REVIEW_VERSION,dumps(policy),confirm,_text(data.get('reviewer'),'검토자',100),_text(data.get('note'),'검토 근거',1000),stamp()))
            return {'approved':True}
        payload, confirm = preview(con,pdf,idx,data.get('spec'),digest)
        _checked_pages(extraction,payload['pages'])
        if path == '/api/source-rule-preview':
            return {'payload':payload,'confirm_sha256':confirm}
        with con:
            con.execute('INSERT OR IGNORE INTO documents VALUES (?,?,?,?,?,?,?,?)',
                        (digest,row['title'],row['version'],str(pdf.resolve()),'',row['page_count'],'unverified',stamp()))
            rule_id = approve(con,pdf,idx,data.get('spec'),data.get('reviewer'),data.get('checked_ids'),data.get('confirm_sha256'),
                              note=_text(data.get('note'),'검토 근거',1000),document_hash=digest)
        return {'rule_id':rule_id}
    raise ValueError('지원하지 않는 요청입니다.')
