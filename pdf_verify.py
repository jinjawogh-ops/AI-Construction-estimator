"""TASK-009 D: independent check of a source page. Python extracts (two extractors + the evidence extractor); Gemini reads
the rendered page on its own after the person approves the exact request; Python compares the two; a person reviews.

Never: sending Python values or answers to the AI, correcting a Python value from the AI reading, approving anything
automatically, or marking a page checked that was not read and reviewed. Incomplete tables stay blocked for new rules.
"""
from __future__ import annotations
import hashlib, json, re, sqlite3, uuid
from collections import Counter
from contextlib import closing
from datetime import datetime

import fitz

import pdf_comparison as pdf_compare
from ai_assist import repository as repo  # noqa: E402
from ai_assist.evidence import EXTRACTOR_VERSION, build_section  # noqa: E402
from ai_assist.gemini import MODELS, GeminiProvider, READ_PROMPT, READ_SCHEMA, media_parts, page_pdf, page_png, preview_body, reader_cells
from ai_assist.provider import ERROR_KINDS, strict_parse  # noqa: E402
from ai_assist.validator import schema_errors  # noqa: E402
from db_engine import PDF_HASH  # noqa: E402

COMPARE_VERSION = 'verify-compare-v6-valve-grid'
VERSIONED_COMPARE = 'verify-compare-v5-table-position'
LABEL = {'match': '일치', 'match_merged': '일치', 'wrong_value': '불일치', 'merged_single_row': '불일치', 'ambiguous': '판정 불가',
         'missing': '누락', 'row_label_mismatch': '누락', 'value_elsewhere': '누락'}
STATUSES = ('일치', '불일치', '누락', '판정 불가', '추가 판독(원문 대조 필요)', '라벨', '원문상 해당 없음', '값 미확인')
DECISIONS = {'source_checked': '원문 대조 완료 — Python 값 확인', 'needs_fix': '원문 대조 결과 추출 보완 필요', 'hold': '보류'}
NOT_A_PERSON = {'', 'auto', 'ai', 'gemini', 'exaone', 'claude', 'gpt', 'test', 'system'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS pdf_verifications (
    verification_id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, document_hash TEXT NOT NULL, pdf_page INTEGER NOT NULL,
    extractor_version TEXT NOT NULL, compare_version TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('image','pdf')), request_sha256 TEXT NOT NULL, status TEXT NOT NULL,
    elapsed_s REAL, usage_json TEXT, result_json TEXT NOT NULL,
    reviewer TEXT, decision TEXT, note TEXT, reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS pdf_reading_proofs (
    verification_id INTEGER PRIMARY KEY REFERENCES pdf_verifications(verification_id),
    run_id INTEGER NOT NULL UNIQUE REFERENCES ai_runs(run_id),
    evidence_sha256 TEXT NOT NULL, archive_sha256 TEXT);
CREATE TABLE IF NOT EXISTS pdf_rechecks (
    verification_id INTEGER PRIMARY KEY REFERENCES pdf_verifications(verification_id),
    original_id INTEGER NOT NULL REFERENCES pdf_reading_proofs(verification_id),
    extractor_version TEXT NOT NULL, compare_version TEXT NOT NULL, result_sha256 TEXT NOT NULL,
    UNIQUE(original_id,extractor_version,compare_version));
CREATE TRIGGER IF NOT EXISTS pdf_reading_proofs_frozen_update BEFORE UPDATE ON pdf_reading_proofs BEGIN SELECT RAISE(ABORT,'immutable reading proof'); END;
CREATE TRIGGER IF NOT EXISTS pdf_reading_proofs_frozen_delete BEFORE DELETE ON pdf_reading_proofs BEGIN SELECT RAISE(ABORT,'immutable reading proof'); END;
CREATE TRIGGER IF NOT EXISTS pdf_rechecks_frozen_update BEFORE UPDATE ON pdf_rechecks BEGIN SELECT RAISE(ABORT,'immutable recheck'); END;
CREATE TRIGGER IF NOT EXISTS pdf_rechecks_frozen_delete BEFORE DELETE ON pdf_rechecks BEGIN SELECT RAISE(ABORT,'immutable recheck'); END;
"""


def _con(server):
    from material_engine import connect
    c = connect(server.db)
    c.executescript(SCHEMA)
    repo.init(c)
    return c


def _page(data, count=982):
    page = data.get('page')
    if type(page) is not int or not 1 <= page <= count:
        raise ValueError('PDF 페이지 범위 오류')
    return page


def _sections(server, page, source=None):
    """Sections whose bounds touch the page, with evidence cells and table status on that page."""
    digest, pdf, index, count = source or (PDF_HASH,server.pdf,server.index,982)
    with closing(sqlite3.connect(index)) as idx:
        rows = idx.execute('SELECT page, y, code FROM headings ORDER BY page, y').fetchall()
        hits = [(p, c) for i, (p, _, c) in enumerate(rows) if p <= page <= (rows[i + 1][0] if i + 1 < len(rows) else count)]
        with fitz.open(pdf) as doc:
            sections=[]
            for p,code in hits:
                sec,ev=build_section(doc,idx,digest,p,code)
                if code=='5-1-1' and sec['meta'][p]['division']=='기계설비부문':
                    from standard_pipe_layout import valve_cells
                    table=next((t for t in sec['tables'] if t['table_no']==1 and t['status']=='complete'),None)
                    if table:
                        try:
                            replacement=valve_cells(doc,table)
                            if source is None:
                                for cell in replacement:
                                    cell['col_path']=['수 량',cell['col_path'][-1]+'(인)']
                            ev=[e for e in ev if e['table_no']!=1]+[{**e,'table_no':1} for e in replacement]
                        except ValueError:
                            table['status']='incomplete'
                            table['reasons'].append('좌우 직종 열과 구경 행 위치를 확인하지 못했습니다.')
                sections.append((code,sec,ev))
            return sections


def records(con, page, digest=PDF_HASH):
    out = []
    for r in con.execute('SELECT v.*,p.run_id AS proof_run,r.original_id,r.result_sha256 FROM pdf_verifications v '
                         'LEFT JOIN pdf_reading_proofs p USING(verification_id) LEFT JOIN pdf_rechecks r USING(verification_id) '
                         'WHERE document_hash=? AND pdf_page=? ORDER BY v.verification_id DESC', (digest, page)):
        error = integrity_problem(con, r)
        out.append(dict(r, integrity_problem=error, result={} if error else json.loads(r['result_json']),
                        usage={} if error else json.loads(r['usage_json'] or '{}')))
    return out


def proof_rows(con, vid):
    return con.execute('SELECT * FROM pdf_reading_proofs WHERE verification_id=?', (vid,)).fetchone()


def read_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def reading_fingerprint(row, run_id):
    fields = ('verification_id','created_at','document_hash','pdf_page','provider','model','mode',
              'request_sha256','status','compare_version','extractor_version','result_json','usage_json')
    return read_hash(json.dumps([run_id,*(row[k] for k in fields)],ensure_ascii=False))


def seal(con, row, run_id, archive_sha=None):
    con.execute('INSERT INTO pdf_reading_proofs VALUES (?,?,?,?)',
                (row['verification_id'],run_id,reading_fingerprint(row,run_id),archive_sha))


def verified_reading(con, row, run_id):
    run = con.execute('SELECT * FROM ai_runs WHERE run_id=?', (run_id,)).fetchone()
    if (run is None or row['provider']!='gemini' or row['status']!='received'
        or any(run[k]!=row[k] for k in ('provider','model','document_hash','status'))
        or run['payload_sha256']!=row['request_sha256'] or run['prompt_version']!=row['compare_version']
        or run['finish_reason']!='stop' or run['http_status']!=200
        or json.loads(run['usage_json'] or '{}')!=json.loads(row['usage_json'] or '{}')):
        raise ValueError('실제 판독 호출 기록과 원문·요청·응답 메타데이터가 다릅니다.')
    result=json.loads(row['result_json'])
    target={'sha256':row['document_hash'],'pdf_page':row['pdf_page']}
    if 'source' in result and result['source']!=target:
        raise ValueError('저장된 판독 대상이 원문 또는 쪽과 다릅니다.')
    reading=result.get('reading')
    if not isinstance(reading,dict) or schema_errors(reading,READ_SCHEMA):
        raise ValueError('검증 가능한 저장 판독 본문이 없습니다.')
    return reading


def sealed_reading(con, row):
    proof = proof_rows(con, row['verification_id'])
    if proof is None or reading_fingerprint(row, proof['run_id']) != proof['evidence_sha256']:
        raise ValueError('저장된 원본 판독 기록의 출처와 무결성을 확인할 수 없습니다.')
    return verified_reading(con, row, proof['run_id'])


MATCH_FIELDS = ('document_hash', 'pdf_page', 'provider', 'model', 'mode', 'request_sha256', 'status')


def integrity_problem(con, row):
    try:
        result = json.loads(row['result_json'])
        usage = json.loads(row['usage_json'] or '{}')
        if not isinstance(result, dict) or not isinstance(usage, dict):
            raise ValueError('판독 기록의 저장 형식이 다릅니다.')
        recheck = con.execute('SELECT * FROM pdf_rechecks WHERE verification_id=?', (row['verification_id'],)).fetchone()
        if recheck:
            original = con.execute('SELECT * FROM pdf_verifications WHERE verification_id=?', (recheck['original_id'],)).fetchone()
            versions = ('extractor_version', 'compare_version')
            if (original is None or any(row[k] != original[k] for k in MATCH_FIELDS)
                or any(row[k] != recheck[k] for k in versions)
                or recheck['result_sha256'] != read_hash(row['result_json'])
                or result.get('source') != {'sha256': row['document_hash'], 'pdf_page': row['pdf_page']}
                or result.get('reading') != sealed_reading(con, original)):
                raise ValueError('저장된 재검증 결과의 해시 또는 원본 연결이 다릅니다.')
        elif row['status'] == 'received' or proof_rows(con, row['verification_id']) is not None:
            sealed_reading(con, row)
        if row['status'] == 'received':
            summary = result.get('summary')
            if not isinstance(summary, dict) or type(summary.get('attention')) is not int or summary['attention'] < 0:
                raise ValueError('판독 결과 요약을 확인할 수 없습니다.')
    except json.JSONDecodeError:
        return '판독 기록의 저장 형식이 다릅니다.'
    except ValueError as ex:
        return str(ex)
    return None


def attest_archive(con, archive, expected_sha, pdf):
    """Trust a separately recorded archive fingerprint, preserving legacy fields as stored."""
    from pathlib import Path
    archive=Path(archive).resolve()
    if pdf_compare.sha256_file(archive)!=expected_sha or pdf_compare.sha256_file(pdf)!=PDF_HASH:
        raise ValueError('보관 DB 또는 등록 원문 SHA-256 불일치')
    counts = {'registered': 0, 'already_verified': 0, 'excluded': {}}
    with closing(sqlite3.connect(archive.as_uri()+'?mode=ro&immutable=1',uri=True)) as original, fitz.open(pdf) as doc:
        original.row_factory=sqlite3.Row
        with con:
            for row in original.execute('SELECT * FROM pdf_verifications'):
                try:
                    if row['provider'] != 'gemini' or row['status'] != 'received':
                        raise ValueError('정상 수신된 Gemini 판독 기록이 아님')
                    if row['document_hash'] != PDF_HASH or row['mode'] != 'image' or not 1 <= row['pdf_page'] <= len(doc):
                        raise ValueError('등록 원문·이미지 방식·쪽이 일치하지 않음')
                    data = page_png(doc, row['pdf_page'])
                    model = row['model']
                    matched = False
                    for thinking in (None, *MODELS.get(model, ())):
                        provider = GeminiProvider(model, key_source=lambda: None)
                        provider.thinking = thinking
                        digest = provider.approval_wire({'body':provider.body_for(media_parts('image',data),schema=READ_SCHEMA)})[1]
                        if digest == row['request_sha256']:
                            matched = True
                            break
                    if not matched:
                        raise ValueError('보관 승인 해시에서 판독 대상 확인 실패')
                    runs = original.execute('SELECT run_id FROM ai_runs WHERE payload_sha256=? AND status=?',
                                            (row['request_sha256'], 'received')).fetchall()
                    if len(runs) != 1:
                        raise ValueError('보관 판독 호출을 하나로 확인하지 못함')
                    run_id = runs[0][0]
                    verified_reading(original, row, run_id)
                    local = con.execute('SELECT * FROM pdf_verifications WHERE verification_id=?',(row['verification_id'],)).fetchone()
                    if local is None or reading_fingerprint(local,run_id) != reading_fingerprint(row,run_id):
                        raise ValueError('사본의 판독 기록이 보관 DB와 다름')
                    verified_reading(con, local, run_id)
                    if proof_rows(con, row['verification_id']):
                        sealed_reading(con, local)
                        counts['already_verified'] += 1
                    else:
                        seal(con, local, run_id, expected_sha)
                        counts['registered'] += 1
                except ValueError as ex:
                    counts['excluded'][row['verification_id']] = str(ex)
            if pdf_compare.sha256_file(archive)!=expected_sha:
                raise ValueError('판독 출처를 확인하는 중 보관 DB가 변경되었습니다.')
    return counts


def recheck(server, con, page, vid, source=None):
    digest,pdf,_,_=source or (PDF_HASH,server.pdf,server.index,982)
    if pdf_compare.sha256_file(pdf)!=digest:
        raise ValueError('등록 원문 SHA-256이 다릅니다.')
    row=con.execute('SELECT * FROM pdf_verifications WHERE verification_id=? AND document_hash=? AND pdf_page=?',
                    (vid,digest,page)).fetchone()
    if row is None:
        raise ValueError('저장된 원본 판독 기록의 출처와 무결성을 확인할 수 없습니다.')
    reading=sealed_reading(con,row)
    version=VERSIONED_COMPARE if source else COMPARE_VERSION
    result=compare(server,page,reading,source)
    if pdf_compare.sha256_file(pdf)!=digest:
        raise ValueError('재검증 중 등록 원문이 변경되었습니다.')
    serialized=json.dumps(result,ensure_ascii=False)
    with con:
        con.execute('BEGIN IMMEDIATE')
        if (row['extractor_version'], row['compare_version']) == (EXTRACTOR_VERSION, version):
            if json.loads(row['result_json']) != result:
                raise ValueError('같은 비교 버전에서 다시 산출한 결과가 다릅니다.')
            return {'verification_id': vid}
        previous=con.execute('SELECT verification_id,result_sha256 FROM pdf_rechecks WHERE original_id=? AND extractor_version=? AND compare_version=?',
                             (vid,EXTRACTOR_VERSION,version)).fetchone()
        if previous:
            stored=con.execute('SELECT * FROM pdf_verifications WHERE verification_id=?',(previous['verification_id'],)).fetchone()
            if stored is None or previous['result_sha256']!=read_hash(serialized) or integrity_problem(con, stored):
                raise ValueError('같은 비교 버전에서 다시 산출한 결과의 해시가 다릅니다.')
            return {'verification_id':previous['verification_id']}
        new=con.execute('INSERT INTO pdf_verifications(created_at,document_hash,pdf_page,extractor_version,compare_version,provider,model,mode,request_sha256,status,result_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                        (datetime.now().isoformat(timespec='seconds'),digest,page,EXTRACTOR_VERSION,version,row['provider'],
                         row['model'],row['mode'],row['request_sha256'],'received',serialized)).lastrowid
        con.execute('INSERT INTO pdf_rechecks VALUES (?,?,?,?,?)',(new,vid,EXTRACTOR_VERSION,version,read_hash(serialized)))
    return {'verification_id':new}


def state(recs):
    """Page state shown on screen. Only a person's review of a reading counts as checked."""
    if not recs:
        return '미검증'
    r = next((r for r in recs if r['extractor_version']==EXTRACTOR_VERSION and
              r['compare_version']==(COMPARE_VERSION if r['document_hash']==PDF_HASH else VERSIONED_COMPARE)), None)
    if r is None:
        if any(r.get('integrity_problem') for r in recs):
            return '이전 판독의 출처 또는 무결성 미확인 · 현재 버전 미검증'
        return '이전 검증 기록 있음 · 현재 버전 미검증'
    if r.get('integrity_problem'):
        return '판독 기록의 출처 또는 무결성 미확인 · 미검증'
    if r['reviewer']:
        return f"사용자 검토 완료({DECISIONS.get(r['decision'], r['decision'])})"
    if r['status'] != 'received':
        return '판독 실패 — 미검증'
    s = r['result']['summary']
    return '판독 완료 · 사용자 검토 전' + (f" · 확인 필요 {s['attention']}건" if s['attention'] else ' · 표시된 차이 없음')


def check(server, con, page, source=None):
    """Python only: two extractors on the page and the evidence extractor's tables. No external request."""
    digest,pdf,_,_=source or (PDF_HASH,server.pdf,server.index,982)
    if pdf_compare.sha256_file(pdf) != digest:
        raise ValueError('등록 PDF가 변경되었습니다. 원문 버전을 확인하세요.')
    cross = pdf_compare.extract(pdf, [page], digest)['pages'][0]
    tables = []
    for code, sec, ev in _sections(server, page, source):
        for t in sec['tables']:
            if t['pdf_page'] == page:
                cells = [e for e in ev if e['kind'] == 'cell' and e['table_no'] == t['table_no']]
                tables.append({'code': code, 'title': sec['title'], 'table_no': t['table_no'], 'status': t['status'],
                               'reasons': t['reasons'][:3], 'cells': len(cells),
                               'calculation_status': t.get('calculation_status'),
                               'review': t['status'] != 'complete' or t.get('calculation_status') == 'cell_review'
                                         or cross['status'] != pdf_compare.NORMAL})
    recs = records(con, page, digest)
    return {'page': page, 'printed_page': cross['printed_page'], 'cross_status': cross['status'],
            'difference_kinds': cross['difference_kinds'], 'tables': tables,
            'review_targets': sum(t['review'] for t in tables), 'adjacent_pages': cross['adjacent_pages_to_review'],
            'state': state(recs), 'records': [_brief(r) for r in recs]}


def _brief(r):
    version = COMPARE_VERSION if r['document_hash'] == PDF_HASH else VERSIONED_COMPARE
    return {k: r[k] for k in ('verification_id', 'created_at', 'model', 'mode', 'status', 'elapsed_s', 'reviewer', 'decision',
                              'note', 'reviewed_at', 'request_sha256', 'extractor_version', 'compare_version')
            } | {'summary': r['result'].get('summary'), 'usage': r['usage'], 'integrity_problem':r.get('integrity_problem'),
                 'can_recheck':not r.get('integrity_problem') and r.get('proof_run') is not None
                                and (r['extractor_version'], r['compare_version']) != (EXTRACTOR_VERSION, version),
                 'original_id':r.get('original_id'),'result_sha256':r.get('result_sha256')}


def prepare(server, con, page, mode, context=None):
    """Preview of the exact request. Reuses a stored reading of the same source, extractor, comparison and model."""
    import ui_manage
    s = ui_manage.ai_choice(server)
    if s['provider'] != 'gemini' or not ui_manage.ai_state(server)['active']:
        raise ValueError('원문 이미지 판독은 Gemini 키를 등록하고 활성화한 경우에만 지원합니다. '
                         'EXAONE 텍스트 분석 결과로 이미지 검증을 대신할 수 없습니다.')
    if mode not in ('image', 'pdf'):
        raise ValueError('판독 방식 오류')
    provider = ui_manage.make_provider(server)
    doc_hash,pdf,_,_=context or (PDF_HASH,server.pdf,server.index,982)
    source = pdf.read_bytes()
    if hashlib.sha256(source).hexdigest() != doc_hash:
        raise ValueError('등록 PDF가 변경되었습니다. 원문 버전을 확인하세요.')
    with fitz.open(stream=source, filetype='pdf') as doc:
        data = page_png(doc, page) if mode == 'image' else page_pdf(doc, page)
    body = provider.body_for(media_parts(mode, data), schema=READ_SCHEMA, max_tokens=32768)
    request = {'url': provider.url, 'body': body}
    wire, digest = provider.approval_wire(request)
    for r in records(con, page, doc_hash):  # reuse only the identical request (provider, model, prompt, schema, image) and versions
        if (not r['integrity_problem'] and r['status'] == 'received' and r['request_sha256'] == digest
                and r['extractor_version']==EXTRACTOR_VERSION and r['compare_version']==(VERSIONED_COMPARE if context else COMPARE_VERSION)):
            return {'reused': True, 'record': _brief(r), 'message': '같은 원본·요청·추출기·비교기의 판독 결과가 있어 다시 호출하지 않았습니다.'}
    server.verify_jobs = getattr(server, 'verify_jobs', {})
    job = next((jid for jid, prepared in server.verify_jobs.items() if prepared['page'] == page and prepared['sha'] == digest and prepared.get('context') == context), None)
    if job is None:
        job = uuid.uuid4().hex
        server.verify_jobs[job] = {'page': page, 'mode': mode, 'model': s['model'], 'request': request, 'sha': digest, 'context':context}
    return {'reused': False, 'job_id': job, 'request_sha256': digest, 'url': provider.url, 'model': s['model'],
            'body_bytes': len(wire), 'body_preview': preview_body(body),
            'mode': mode, 'prompt': READ_PROMPT, 'media_bytes': len(data), 'media_sha256': hashlib.sha256(data).hexdigest(),
            'sent': ['판독 지시문', f"PDF {page}쪽 {'PNG 이미지(200 DPI)' if mode == 'image' else '1쪽 PDF'}"],
            'not_sent': ['Python 추출값', '기준값·정답', '근거 ID', '회사 자료', 'API 키(헤더로만 전송)']}


def _name(title):
    """Printed table name without the item code and the revision note."""
    bare = re.sub(r'^\s*\d+-\d+-\d+\s*', '', str(title))
    return pdf_compare.canon(re.sub(r"\(['‘’]?\d{2}[^()]*\)\s*$", '', bare))


def bind_tables(parsed, cells, ref, sections):
    """AI table number -> source item code, or the reason it stays unidentified. The AI's own title is never enough:
    the code must be a section with cells on this page, the printed name must equal that section's name, no other section
    may fit the table's labels better, and the bound tables must keep the printed top-to-bottom order. Values are not read."""
    out = []
    for ti, t in enumerate(parsed.get('tables', []), 1):
        title = str(t.get('title') or '')
        m = re.match(r'\s*(\d+-\d+-\d+)', title)
        code = m.group(1) if m else None
        own = [c for c in cells if c['id'].startswith(f't{ti}c')]
        fit = Counter()
        for src in sections:
            gts = [g for g in ref if g['table'].startswith(src + ':')]
            fit[src] = sum(any(pdf_compare.path_in(g['row'], x['row'], g['unit'])
                               and pdf_compare.path_in(g['col'], x['col'], g['unit'], x.get('unit')) for g in gts) for x in own)
        reason = ('제목에 품셈 코드 없음' if not code else '이 쪽에 그 코드의 값 표가 없음' if code not in sections
                  else '제목의 표 이름이 원문과 다름' if _name(title) != _name(sections[code][0])
                  else '라벨이 다른 원문 표에 더 맞음' if fit[code] < max(fit.values()) else '')
        out.append({'ai_table': ti, 'title': title, 'code': None if reason else code, 'reason': reason})
    ys = [sections[x['code']][1] for x in out if x['code']]
    if ys != sorted(ys):  # which title is wrong cannot be told, so none of them is used
        for x in out:
            if x['code']:
                x.update(code=None, reason='표 순서가 원문 위치와 다름')
    return out


def compare(server, page, parsed, source=None):
    """Python cells are the reference; the AI reading never changes them."""
    ref, sections = [], {}
    for code, sec, ev in _sections(server, page, source):
        tops = [t['bbox'][1] for t in sec['tables'] if t['pdf_page'] == page]
        if tops and any(e['kind'] == 'cell' and e['pdf_page'] == page for e in ev):
            sections[code] = (sec['title'], min(tops))
        held = {t['table_no'] for t in sec['tables'] if t['status'] != 'complete'}
        ref += [{'table': f"{code}:t{e['table_no']}", 'page': page, 'row': e['row_path'] or [], 'col': e['col_path'] or [],
                 'value': e['value'], 'unit': e['unit'], 'id': e['evidence_id'],
                 'calculation_status': e.get('calculation_status'), 'held': e['table_no'] in held}
                for e in ev if e['kind'] == 'cell' and e['pdf_page'] == page]
    cells, _ = reader_cells(parsed, page)
    binding = bind_tables(parsed, cells, ref, sections)
    bound = {f"t{x['ai_table']}": x['code'] for x in binding}
    for x in cells:
        x['code'] = bound.get(x['id'].split('c')[0])
    res, extra = pdf_compare.match_cells(ref, cells)
    # Two ways a cell could still be tied to the wrong source table; both stay '판정 불가' even when the number agrees.
    claims, spread = {}, {}
    for r in res:
        for cid in r['candidates']:
            claims.setdefault(cid, set()).add(r['gt']['table'])
            spread.setdefault(cid.split('c')[0], set()).add(r['gt']['table'])
    unclear = {k for k, v in spread.items() if not bound.get(k) and len(v) > 1}  # unidentified table fitting several tables
    seen = {}  # the same row and column returned twice by one AI table: neither copy is accepted, equal or not
    for x in cells:
        seen.setdefault((x['id'].split('c')[0], tuple(map(pdf_compare.canon, x['row'])), tuple(map(pdf_compare.canon, x['col']))), []).append(x['id'])
    repeated = {cid for ids in seen.values() if len(ids) > 1 for cid in ids}
    for r in res:
        if any(len(claims[cid]) > 1 or cid.split('c')[0] in unclear or cid in repeated for cid in r['candidates']):
            r.update(status='ambiguous', got=sorted({str(x['value']) for x in cells if x['id'] in r['candidates']}))
    digest, pdf = source[:2] if source else (PDF_HASH, server.pdf)
    with fitz.open(pdf) as doc:
        on_page = set(re.findall(r'\d+(?:\.\d+)?', doc[page - 1].get_text()))
        found = [(t.bbox[1], t.extract()) for t in doc[page - 1].find_tables().tables]

    def grids(code):
        """Printed grids of the bound section; every grid on the page for an unidentified table."""
        if code is None:
            return [g for _, g in found]
        low = sections[code][1] - 2
        high = min([y - 2 for _, y in sections.values() if y - 2 > low], default=float('inf'))
        return [g for y, g in found if low <= y < high]

    blank = lambda v: str(v).strip() in pdf_compare.DASH | {''}
    # Only a hint that a number may be invented: being printed somewhere on the page never makes a value correct.
    absent = lambda v: not blank(v) and pdf_compare.norm_value(v, None)[0] not in on_page
    rows = []
    for r in res:
        got = r.get('got')
        status = '값 미확인' if r['status'] == 'wrong_value' and blank(got) else LABEL[r['status']]
        rows.append({'evidence_id': r['gt']['id'], 'table': r['gt']['table'], 'row': r['gt']['row'], 'col': r['gt']['col'],
                     'python': r['gt']['value'], 'gemini': got, 'gemini_cells': r['candidates'], 'status': status,
                     'held_table': r['gt']['held'],
                     'not_in_source_text': any(absent(v) for v in ([got] if isinstance(got, str) else got or []))})
    added = []
    for x in extra:
        value, own = str(x['value']).strip(), grids(x['code'])
        hits = [v for g in own for v in pdf_compare.printed_cell(g, x['row'], x['col'])]
        dash = len(hits) == 1 and hits[0] in pdf_compare.DASH
        if x['id'] in repeated:
            status = '판정 불가'
        elif blank(value):
            status = '원문상 해당 없음' if dash else '값 미확인'
        elif (x['row'] and pdf_compare.canon(value) == pdf_compare.canon(x['row'][-1])
              and any(pdf_compare.label_column(g, x['col']) for g in own)):
            status = '라벨'
        elif dash:
            status = '불일치'  # a number where the same printed row and column hold '-'
        else:
            status = '추가 판독(원문 대조 필요)'
        added.append({'id': x['id'], 'source_code': x['code'], 'row': x['row'], 'col': x['col'], 'unit': x['unit'],
                      'gemini': x['value'], 'status': status, 'not_in_source_text': absent(x['value'])})
    counts = Counter(r['status'] for r in rows + added)
    settled = ('일치', '라벨', '원문상 해당 없음')
    return {'rows': rows, 'added': added, 'uncertain': parsed.get('uncertain', []), 'reading': parsed,
            'source': {'sha256': digest, 'pdf_page': page}, 'table_binding': binding,
            'summary': {'python_cells': len(ref), 'gemini_cells': len(cells), **{k: counts.get(k, 0) for k in STATUSES},
                        'not_in_source_text': sum(absent(x['value']) for x in cells),  # matched or not
                        'attention': sum(v for k, v in counts.items() if k not in settled),
                        'held_tables': len({r['gt']['table'] for r in res if r['gt']['held']})}}


def send(server, con, job_id, confirm, expected_context=None):
    import ui_manage
    with ui_manage.external_call(server):
        with server.ai_settings_lock:
            jobs = getattr(server, 'verify_jobs', {})
            job = jobs.get(job_id)
            if job is None:
                raise ValueError('판독 요청이 없거나 이미 처리됐습니다. 다시 준비하세요(설정을 바꾸면 이전 승인은 사라집니다).')
            if confirm != job['sha']:
                raise ValueError('확인한 해시가 준비된 요청과 다릅니다. 전송하지 않았습니다.')
            context=job.get('context')
            if context != expected_context:
                raise ValueError('승인한 요청의 원문 버전이 다릅니다.')
            doc_hash,pdf,_,_=context or (PDF_HASH,server.pdf,server.index,982)
            if pdf_compare.sha256_file(pdf) != doc_hash:
                raise ValueError('승인 이후 원문이 바뀌었습니다. 전송하지 않았습니다.')
            provider = ui_manage.make_provider(server)
            if (getattr(provider, 'url', None) != job['request']['url']
                    or provider.approval_wire(job['request'])[1] != job['sha']):
                raise ValueError('제공자 또는 모델이 바뀌어 승인한 요청과 다릅니다. 전송하지 않았습니다.')
            if not provider.key():
                raise ValueError('Gemini API 키를 먼저 입력하세요.')
            version=VERSIONED_COMPARE if context else COMPARE_VERSION
            run = ui_manage.reserve_gemini(server, con, job['model'], job['sha'], version,
                                            len(READ_PROMPT), 'json_schema', document_hash=doc_hash)
            del jobs[job_id]
            provider.step = f"verify:{job['mode']}:{job['page']}"
            provider.approved = {provider.step: job['sha']}
            server.ai_send_gate.start()
        r = provider.post(job['request']['body'], timeout=ui_manage.TIMEOUT['gemini'])
        parsed, problems = strict_parse(r.content, r.finish_reason) if r.ok else (None, [r.error_kind])
        if parsed is not None:
            problems = schema_errors(parsed, READ_SCHEMA)[:30]
            if not problems and not (any(t['cells'] for t in parsed['tables']) or any(s.strip() for s in parsed['notes'])):
                problems = ['판독한 표 셀 또는 주석이 없습니다.']
        error = r.error_kind if not r.ok else 'invalid_json' if parsed is None or problems else None
        if not error and pdf_compare.sha256_file(pdf) != doc_hash:
            error, problems = 'source_changed', ['응답 중 등록 PDF 변경']
        result = ((compare(server, job['page'], parsed, context) if context else compare(server,job['page'],parsed)) if not error else
                  {'error_kind': error, 'message': ERROR_KINDS.get(error, error), 'problems': problems})
        status = 'analysis_failed' if error else 'received'
        with con:
            vid = con.execute('INSERT INTO pdf_verifications (created_at, document_hash, pdf_page, extractor_version, compare_version, '
                              'provider, model, mode, request_sha256, status, elapsed_s, usage_json, result_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                              (datetime.now().isoformat(timespec='seconds'), doc_hash, job['page'], EXTRACTOR_VERSION, version,
                               'gemini', job['model'], job['mode'], job['sha'], status, r.elapsed_s, json.dumps(r.usage or {}),
                               json.dumps(result, ensure_ascii=False))).lastrowid
            if not error:
                seal(con,con.execute('SELECT * FROM pdf_verifications WHERE verification_id=?',(vid,)).fetchone(),run)
            repo.finish_run(con, run, r, error, problems)
    return {'verification_id': vid, 'status': status, 'result': result, 'elapsed_s': r.elapsed_s, 'usage': r.usage,
            'state': state(records(con, job['page'], doc_hash))}


def review(con, data, digest=PDF_HASH):
    vid, who, decision, note = data.get('verification_id'), str(data.get('reviewer') or '').strip(), data.get('decision'), str(data.get('note') or '').strip()
    r = con.execute('SELECT * FROM pdf_verifications WHERE verification_id=? AND document_hash=?', (vid,digest)).fetchone()
    if r is None:
        raise ValueError('판독 기록이 없습니다.')
    error = integrity_problem(con, r)
    if error:
        raise ValueError(error)
    if who.casefold() in NOT_A_PERSON or who.casefold().startswith(('test', 'auto')):
        raise ValueError('사람 검토자 이름이 필요합니다.')
    if decision not in DECISIONS:
        raise ValueError('검토 결정 값 오류')
    if r['extractor_version']!=EXTRACTOR_VERSION or r['compare_version']!=(COMPARE_VERSION if digest==PDF_HASH else VERSIONED_COMPARE):
        raise ValueError('이전 검증 버전 기록입니다. 현재 버전으로 원문을 다시 판독하세요.')
    summary = json.loads(r['result_json']).get('summary') or {}
    if r['status'] != 'received' and decision == 'source_checked':
        raise ValueError('판독에 실패한 기록은 원문 대조 완료로 처리할 수 없습니다.')
    if summary.get('attention') and not note:
        raise ValueError('불일치·누락·추가 수치가 있으면 원문을 본 결과를 의견에 적어야 합니다.')
    with con:
        con.execute('UPDATE pdf_verifications SET reviewer=?, decision=?, note=?, reviewed_at=? WHERE verification_id=?',
                    (who, decision, note, datetime.now().isoformat(timespec='seconds'), vid))
    return {'state': state(records(con, r['pdf_page'],digest)), 'note': '검토 기록만 남깁니다. 추출값·표 상태·규칙은 바뀌지 않습니다.'}


def handle(server, con, path, data):
    context=None
    if 'candidate_id' in data:
        from source_registry import candidate_paths
        row,pdf,idx=candidate_paths(server,con,data['candidate_id'])
        context=(row['sha256'],pdf,idx,row['page_count'])
    digest,pdf,_,count=context or (PDF_HASH,server.pdf,server.index,982)
    if path!='/api/verify-send' and pdf_compare.sha256_file(pdf) != digest:
        raise ValueError('등록 PDF가 변경되었습니다. 원문 버전을 확인하세요. 이전 검증 기록은 이 파일에 적용되지 않습니다.')
    con.executescript(SCHEMA)
    repo.init(con)
    if path == '/api/verify-check':
        return check(server, con, _page(data,count), context)
    if path == '/api/verify-prepare':
        with server.ai_settings_lock:
            return prepare(server, con, _page(data,count), data.get('mode', 'image'), context)
    if path == '/api/verify-send':
        return send(server, con, str(data.get('job_id', '')), str(data.get('confirm_sha256', '')), context)
    if path == '/api/verify-review':
        return review(con, data,digest)
    if path == '/api/verify-result':
        r = next((x for x in records(con, _page(data,count),digest) if x['verification_id'] == data.get('verification_id')), None)
        if r is None:
            raise ValueError('판독 기록이 없습니다.')
        if r['integrity_problem']:
            raise ValueError(r['integrity_problem'])
        original=next((x for x in records(con,r['pdf_page'],digest) if x['verification_id']==r['original_id']),None) if r['original_id'] else None
        return {**_brief(r), 'result': r['result'], 'original':_brief(original) if original else None}
    if path == '/api/verify-recheck':
        vid=data.get('verification_id')
        if type(vid) is not int:
            raise ValueError('재검증할 최초 판독 기록을 선택하세요.')
        return recheck(server,con,_page(data,count),vid,context)
    raise ValueError('not found')


if __name__=='__main__':
    import argparse
    from pathlib import Path

    parser=argparse.ArgumentParser(description='독립 보관 SHA-256으로 확인된 과거 이미지 판독을 별도 DB 사본에서 재검증 가능하게 등록합니다.')
    parser.add_argument('--archive',required=True,type=Path)
    parser.add_argument('--archive-sha256',required=True)
    parser.add_argument('--copy-db',required=True,type=Path)
    parser.add_argument('--pdf',required=True,type=Path)
    args=parser.parse_args()
    archive,target=args.archive.resolve(strict=True),args.copy_db.resolve(strict=True)
    if target.samefile(archive):
        parser.error('원본과 다른 DB 사본을 지정하세요.')
    with closing(sqlite3.connect(target.as_uri()+'?mode=rw',uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(SCHEMA)
        counts = attest_archive(db,archive,args.archive_sha256,args.pdf)
        print(json.dumps(counts, ensure_ascii=False))
        if not counts['registered']:
            raise SystemExit(1)
