"""D39 / TASK-005: when each source was last checked, independently for the standard PDF, wages and prices.

An append-only log. A source needs a refresh when 90 days have passed since the last *successful* check
(new material found or no change). A failed or undetermined check never moves that date, and nothing here
downloads, registers or replaces a PDF, wage or price version.
"""
from __future__ import annotations
import argparse, html, json, re
from contextlib import closing
from datetime import date
from pathlib import Path
from db_engine import connect as base_connect, dumps, stamp
from standard_rules import migrate as migrate_base

SCHEMA = '''
CREATE TABLE IF NOT EXISTS source_checks (
    check_id INTEGER PRIMARY KEY, source_key TEXT NOT NULL CHECK(source_key IN ('standard_pdf','wage','material')),
    checked_on TEXT NOT NULL, result TEXT NOT NULL CHECK(result IN ('new_found','no_change','failed','unverified')),
    method TEXT NOT NULL CHECK(method IN ('manual','automatic')), checker TEXT NOT NULL CHECK(length(trim(checker))>0),
    note TEXT NOT NULL CHECK(length(trim(note))>0), detail_json TEXT NOT NULL, recorded_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS source_checks_no_update BEFORE UPDATE ON source_checks
BEGIN SELECT RAISE(ABORT,'check log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS source_checks_no_delete BEFORE DELETE ON source_checks
BEGIN SELECT RAISE(ABORT,'check log is append-only'); END;
'''
EQUIPMENT_SCHEMA = SCHEMA.replace('source_checks', 'equipment_checks').replace("'standard_pdf','wage','material'", "'equipment'")
SOURCES = {'standard_pdf': '표준품셈 원문', 'wage': '노임단가', 'material': '공식 자재 단가', 'equipment': '건설기계 기계경비'}
CAK_STANDARDS = 'https://www.cak.or.kr/lay1/bbs/S1T43C44/A/15/list.do'
KICT_NOTICE = 'https://cost.kict.re.kr/#/notice/file/detail/44862'
CODIL_ERRATA = 'https://www.codil.or.kr/filebank/files/202601/helpdesk/FILE_000000000011032_4.PDF?atchFileId=FILE_000000000011032&fileSn=4'
PPS_CATALOG = 'https://www.data.go.kr/catalog/15151386/fileData.json'
PPS_PAGE = 'https://www.data.go.kr/data/15151386/fileData.do'
EQUIPMENT_NOTICE = 'https://www.cak.or.kr/lay1/bbs/S1T43C45/A/15/view.do?article_seq=153566'
SOURCE_LINKS = {'standard_pdf': KICT_NOTICE, 'wage': 'https://www.cak.or.kr/lay1/bbs/S1T41C42/A/14/list.do',
                'material': PPS_PAGE, 'equipment': EQUIPMENT_NOTICE}
RESULTS = {'new_found': '신규 자료 발견', 'no_change': '변경 없음', 'failed': '확인 실패', 'unverified': '미확인'}
SUCCESS = ('new_found', 'no_change')
REFRESH_DAYS = 90
EQUIPMENT_2026_SHA = '16f46c028f25a16d8c5dd4a87d108533b79d101848f04d52073928ad54712891'


def migrate(path):
    return migrate_base(path, 'equipment_checks', SCHEMA + EQUIPMENT_SCHEMA)


def record(con, source_key, result, checker, note, method='manual', detail=None, checked_on=None, published_on=None):
    today = date.today().isoformat()
    if source_key == 'material' and result == 'new_found' and not published_on:
        raise ValueError('새 단가 발표 자료는 발표일(자료 기준일)을 입력해야 이전 자료를 표시할 수 있습니다.')
    if published_on:
        if result != 'new_found':
            raise ValueError('새 발표일은 신규 자료 발견 기록에만 입력합니다.')
        if date.fromisoformat(published_on).isoformat() > today:
            raise ValueError('발표일은 미래일 수 없습니다.')
        detail = {**(detail or {}), 'published_on': published_on}
    checked_on = checked_on or today
    if source_key not in SOURCES or result not in RESULTS:
        raise ValueError('확인 대상 또는 결과 값이 올바르지 않습니다.')
    if not (isinstance(checker, str) and checker.strip() and isinstance(note, str) and note.strip()) or len(note) > 1000 or len(checker) > 100:
        raise ValueError('확인자와 확인 근거(무엇을 보고 확인했는지)를 입력하세요.')
    if date.fromisoformat(checked_on).isoformat() > today:
        raise ValueError('확인일은 미래일 수 없습니다.')
    with con:
        table = 'equipment_checks' if source_key == 'equipment' else 'source_checks'
        con.execute(f'INSERT INTO {table}(source_key,checked_on,result,method,checker,note,detail_json,recorded_at) VALUES (?,?,?,?,?,?,?,?)',
                    (source_key, checked_on, result, method, checker.strip(), note.strip(), dumps(detail or {}), stamp()))


def lifecycle(con, key, latest_state):
    """Where each official source stands, stage by stage. A stage is counted only from records the program itself holds;
    a listing seen on the public board is "discovered", never "verified" or "approved"."""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def count(sql, *args, need=()):
        return con.execute(sql, args).fetchone()[0] if all(t in tables for t in need) else 0

    log = 'equipment_checks' if key == 'equipment' else 'source_checks'
    discovered = latest_state == 'new_found' or count(
        f"SELECT COUNT(*) FROM {log} WHERE source_key=? AND (result IN ('new_found','no_change') OR (method='automatic' AND result='unverified'))", key, need=(log,)) > 0
    if key == 'standard_pdf':
        registered = count('SELECT COUNT(*) FROM documents', need=('documents',)) + count(
            "SELECT COUNT(*) FROM source_documents WHERE kind='standard'", need=('source_documents',))
        reference = count("SELECT COUNT(DISTINCT doc_id) FROM source_document_reviews WHERE decision='approved_for_reference' AND doc_id IN "
                          "(SELECT doc_id FROM source_documents WHERE kind='standard')", need=('source_documents', 'source_document_reviews'))
        calculation = count('SELECT COUNT(*) FROM documents', need=('documents',)) + count(
            'SELECT COUNT(DISTINCT doc_id) FROM source_calculation_approvals', need=('source_calculation_approvals',))
        verified = registered
    elif key == 'wage':
        registered = count('SELECT COUNT(*) FROM wage_versions', need=('wage_versions',))
        verified = count("""SELECT COUNT(*) FROM wage_versions
                            WHERE json_extract(payload_json,'$.local_source_check')='PDF·HWPX 대조'
                              AND json_extract(payload_json,'$.source.hwpx_cross_checked')=1""", need=('wage_versions',))
        reference = count("SELECT COUNT(*) FROM wage_versions WHERE review_status='user_reviewed'", need=('wage_versions',))
        calculation = count("""SELECT COUNT(*) FROM wage_versions WHERE EXISTS (
                              SELECT 1 FROM json_each(payload_json,'$.rates') AS rate
                              WHERE json_extract(rate.value,'$.krw_per_day')>0)""", need=('wage_versions',))
    elif key == 'material':
        registered = count("SELECT COUNT(*) FROM price_candidates WHERE kind='material' AND source_type='official_file'", need=('price_candidates',))
        verified = registered
        reference = calculation = count("SELECT COUNT(DISTINCT candidate_id) FROM price_selections WHERE candidate_id IN "
                                        "(SELECT candidate_id FROM price_candidates WHERE kind='material' AND source_type='official_file')",
                                        need=('price_selections', 'price_candidates'))
    else:
        from equipment_source_review import attachment_record
        registered = count('SELECT COUNT(*) FROM source_documents WHERE sha256=?', EQUIPMENT_2026_SHA, need=('source_documents',))
        verified = registered  # the stored file's SHA-256 is the known official attachment's
        if 'equipment_attachment_checks' in tables:
            for sid, digest in con.execute("SELECT doc_id,sha256 FROM source_documents WHERE kind='other'"):
                record=attachment_record(con,sid)
                if not record:
                    continue
                registered += digest!=EQUIPMENT_2026_SHA
                if digest!=EQUIPMENT_2026_SHA and record['state']=='attachment_match':
                    verified += 1
                discovered = discovered or record.get('attachment_id') is not None
        reference = count('SELECT COUNT(*) FROM equipment_source_reviews', need=('equipment_source_reviews',))
        calculation = count('SELECT COUNT(DISTINCT profile_key) FROM equipment_profiles', need=('equipment_profiles',))
    stages = [('discovered', '공식 목록에서 확인', bool(discovered), None),
              ('registered', '자료 등록', registered > 0, registered),
              ('verified', '원문 검증', verified > 0, verified),
              ('reference', '참고 승인', reference > 0, reference),
              ('calculation', '계산 적용 승인', calculation > 0, calculation)]
    if key == 'wage':
        stages[2] = ('verified', 'PDF·HWPX 교차 대조', verified > 0, verified)
        stages[3] = ('reference', '사람 검토 승인', reference > 0, reference)
        stages[4] = ('calculation', '계산 적용 가능(기준일·직종 조건)', calculation > 0, calculation)
    return [{'stage': k, 'label': label, 'done': done, 'count': n} for k, label, done, n in stages]


def status(con, today=None):
    today = date.fromisoformat(today) if today else date.today()
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    out = []
    for key, label in SOURCES.items():
        table = 'equipment_checks' if key == 'equipment' else 'source_checks'
        rows = con.execute(f'SELECT * FROM {table} WHERE source_key=? ORDER BY checked_on, check_id', (key,)).fetchall() if table in tables else []
        latest = dict(rows[-1]) if rows else None
        detail = json.loads(latest['detail_json']) if latest else {}
        success = next((r['checked_on'] for r in reversed(rows) if r['result'] in SUCCESS), None)
        age = (today - date.fromisoformat(success)).days if success else None
        check_scope = {
            'wage': '공개 게시 목록의 발표분·적용일 비교. 노임 첨부 교체 자동 확인 미지원.',
            'material': '조달청 공개 목록의 파일 식별자·기준일 비교. 자재 첨부 교체 자동 확인 미지원.',
        }.get(key)
        out.append({'source': key, 'label': label, 'state': latest['result'] if latest else 'unverified',
                    'state_label': RESULTS[latest['result'] if latest else 'unverified'],
                    'last_checked_on': latest['checked_on'] if latest else None, 'last_success_on': success,
                    'days_since_success': age, 'needs_refresh': age is None or age >= REFRESH_DAYS,
                    'method': latest['method'] if latest else None, 'listing_year': detail.get('listing_year'),
                    'same_year_revision': 'unverified' if key in ('standard_pdf','equipment') else None,
                    'url': SOURCE_LINKS[key], 'errata_url': CODIL_ERRATA if key=='standard_pdf' else None,
                    'note': latest['note'] if latest else '확인 기록 없음', 'check_scope': check_scope,
                    'stages': lifecycle(con, key, latest['result'] if latest else 'unverified')})
    return out


def published_wage_reports(page_html):
    """(effective date, title) of every half-year wage report listed on the association's public board."""
    text = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', page_html)).split())
    found = {(f"{y}-{'01' if half == '상' else '09'}-01", f'{y}년 {half}반기 적용 건설업 임금실태조사 보고서')
             for y, half in re.findall(r'(20\d\d)년 ([상하])반기 적용 건설업 임금실태조사 보고서', text)}
    return sorted(found, reverse=True)


def check_wage(con, checker, get=None, today=None):
    """Read the public list page once and compare with the newest registered wage version. Registers nothing."""
    from wage_collect import http_get, LIST_URL
    try:
        reports = published_wage_reports((get or (lambda url: http_get(url, limit=2_000_000, timeout=8)))(LIST_URL).decode('utf-8', 'replace'))
        if not reports:
            raise ValueError('게시 목록에서 임금실태조사 보고서를 찾지 못함')
        registered = con.execute('SELECT MAX(effective_date) FROM wage_versions').fetchone()[0]
        newest, title = reports[0]
        result = 'new_found' if registered is None or newest > registered else 'no_change'
        note = f'공식 게시 목록 최신: {title}(적용 {newest}) / 등록 노임 최신 적용일: {registered or "없음"}'
        detail = {'url': LIST_URL, 'latest_published': newest, 'registered_latest': registered}
    except Exception as ex:  # a check that could not be completed is recorded as failed, never as success
        result, note, detail = 'failed', f'자동 확인 실패: {type(ex).__name__}', {'url': LIST_URL}
    record(con, 'wage', result, checker, note, 'automatic', detail, today)
    return result, note


def catalog_get(url):
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    with urllib.request.build_opener(NoRedirect).open(url, timeout=8) as response:
        data = response.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError('응답 크기 초과')
    return data


def standard_years(con, tables):
    from db_engine import PDF_HASH
    from source_registry import calculation_versions

    def year(text):
        m = re.search(r'(?<!\d)(20\d\d)(?!\d)', text)
        return m[1] if m else ''

    base = con.execute('SELECT title FROM documents WHERE sha256=?', (PDF_HASH,)).fetchone() if 'documents' in tables else None
    approved = [year(base[0])] if base else []
    approved += [year(v['title']) or year(v['version']) for v in calculation_versions(con)]
    # TASK-011F: a rejected candidate is neither a valid registration nor waiting for review; it is reported as rejected.
    docs = [(year(r[1]) or year(r[2]), review_decision(con, tables, r[0])) for r in con.execute(
        "SELECT doc_id,title,version FROM source_documents WHERE kind='standard'")] if 'source_documents' in tables else []
    registered = [y for y, d in docs if d != 'rejected']
    rejected = [y for y, d in docs if d == 'rejected']
    return max(registered+approved, default=''), max(approved, default=''), max(rejected, default='')


def review_decision(con, tables, doc_id):
    row = con.execute('SELECT decision FROM source_document_reviews WHERE doc_id=? ORDER BY review_id DESC LIMIT 1',
                      (doc_id,)).fetchone() if 'source_document_reviews' in tables else None
    return row[0] if row else None


ERRATA_FILE = re.compile(r'(20\d\d)년?[_ ]?건설공사[_ ]?표준품셈[_ ]?정오표[_ ]?(\d+)[_ ]?차')


def errata_rounds(page_html):
    """{year: highest errata round} from the attachment file names on the association's public standard-estimate board."""
    found = {}
    for year, number in ERRATA_FILE.findall(html.unescape(page_html)):
        found[year] = max(found.get(year, 0), int(number))
    return found


def registered_round(con, tables, year):
    """Highest errata round named in the title or version of a standard registered for that year (0 when none is named)."""
    from db_engine import PDF_HASH
    titles = []
    if 'documents' in tables:
        titles += [' '.join(map(str, r)) for r in con.execute('SELECT title,version FROM documents')]
    if 'source_documents' in tables:
        titles += [' '.join(map(str, r)) for r in con.execute("SELECT title,version FROM source_documents WHERE kind IN ('standard','errata')")]
    rounds = [int(m[1]) for t in titles if year in t for m in [re.search(r'정오표\s*(\d+)\s*차', t)] if m]
    return max(rounds, default=0)


def annual_check(con, key, latest, rounds=None):
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if key == 'standard_pdf':
        registered, approved, rejected = standard_years(con, tables)
        label = '개정 안내'
        pending = '발행 원문을 확인해 등록하세요.' if latest>registered else '등록 후보의 검토 및 계산 적용 승인을 확인하세요.'
        guidance = '같은 연도 정오표와 최종 원문은 공사비원가관리센터 또는 건설기술정보시스템에서 확인하세요.'
        table = 'source_checks'
    else:
        # Only the identified CAK attachment can be matched to this annual listing.
        doc = con.execute("SELECT doc_id FROM source_documents WHERE sha256=?", (EQUIPMENT_2026_SHA,)).fetchone() if 'source_documents' in tables else None
        reviewed = review_decision(con, tables, doc[0]) if doc else None
        registered = '2026' if doc and reviewed != 'rejected' else ''
        rejected = '2026' if reviewed == 'rejected' else ''
        approved = registered if reviewed == 'approved_for_reference' else ''
        label = '산출표'
        pending = '공식 파일을 확인해 등록하세요.' if latest>registered else '등록 파일의 참고 검토를 확인하세요.'
        guidance = '게시 목록으로 동일 연도 파일 개정이나 설계 적용 여부를 확정할 수 없습니다.'
        table = 'equipment_checks'
    if key == 'standard_pdf' and rounds is not None:
        known = registered_round(con, tables, latest)
        listed = rounds.get(latest, 0)
        if listed > known:
            return 'new_found', (f'대한건설협회 공개 목록에서 {latest}년 건설공사 표준품셈 정오표 {listed}차 첨부를 발견했습니다'
                                 f'(등록 원문에 표시된 정오표 {known or "없음"}차). 원문을 확인해 등록하고 영향을 검토하세요.')
        guidance += (f' 공개 목록의 {latest}년 정오표 첨부: {listed}차까지 확인됨.' if listed
                     else f' 공개 목록에서 {latest}년 정오표 첨부는 발견되지 않았습니다(없다는 뜻이 아니라 이 목록에서 식별하지 못했다는 뜻).')
    years = [registered, approved, rejected]  # a rejected file of that year was already seen: not a new discovery
    for raw, note in con.execute(f"SELECT detail_json,note FROM {table} WHERE source_key=? AND method='automatic'", (key,)):
        value = json.loads(raw).get('listing_year')
        legacy = re.search(r'공개 목록 (20\d\d)년', note)
        if value or legacy:
            years.append(value or legacy[1])
    if latest > max(years):
        return 'new_found', f'대한건설협회 공개 목록 {latest}년 {label} 발견 · {pending}'
    review = '계산 적용 연도' if key=='standard_pdf' else '참고 승인 자료'
    return 'unverified', (f'{latest}년 {label} 재확인 · 등록 {registered or "없음"}' + (f' · 반려 {rejected}' if rejected else '')
                          + f' · {review} {approved or "없음"}. '
                          + (pending+' ' if latest>approved else '') + guidance)


def check_public(con, key, checker, get=None):
    """Read public metadata only. Never fetch or apply a document or a price."""
    from wage_collect import http_get
    if key == 'wage':
        return check_wage(con, checker, get)
    if key not in ('standard_pdf', 'material', 'equipment'):
        raise ValueError('자동 확인 대상이 아닙니다.')
    url = (PPS_CATALOG if key == 'material' else CAK_STANDARDS.replace('C44','C45') if key == 'equipment' else CAK_STANDARDS)
    publication = None
    latest = None
    try:
        if key == 'material':
            meta = json.loads((get or catalog_get)(url))
            m = re.fullmatch(r'조달청_공사원가_정기자재단가_(\d{8})', meta['alternateName'])
            if meta['identifier'] != '15151386' or not m:
                raise ValueError('공식 파일 식별자를 확인하지 못했습니다.')
            tag = m[1]
            source_day = date.fromisoformat(f'{tag[:4]}-{tag[4:6]}-{tag[6:]}').isoformat()
            if source_day > date.today().isoformat():
                raise ValueError('자료 기준일이 미래입니다.')
            imported = con.execute("""SELECT MAX(source_date) FROM price_candidates WHERE kind='material'
                AND source_type='official_file' AND json_extract(payload_json,'$.source_url')=?""", (PPS_PAGE,)).fetchone()[0]
            result = 'new_found' if imported is None or source_day > imported else 'no_change'
            publication = source_day if result == 'new_found' else None
            note = f'이 조달청 정기자재단가 파일 기준일 {source_day} · 등록 {imported or "없음"}. 다른 자재 가격 자료는 별도 확인.'
        else:
            page = (get or (lambda u: http_get(u, limit=2_000_000, timeout=8)))(url).decode('utf-8')
            text = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', page)).split())
            if key == 'equipment':
                years = re.findall(r'(20\d\d)년 건설기계의 기계경비 산출표', text)
            else:
                years = ['20'+y[-2:] for y in re.findall(r'(?<!\d)((?:20)?\d\d)년 적용 건설공사 표준품셈 개정사항', text)]
            if not years:
                raise ValueError('공식 게시 목록의 발행 제목을 확인하지 못했습니다.')
            latest = max(years)
            rounds = errata_rounds(page) if key == 'standard_pdf' else None
            result, note = annual_check(con,key,latest,rounds)
            record(con,key,result,checker,note,'automatic',{'url':url,'listing_year':latest,**({'errata_rounds':rounds} if rounds is not None else {})})
            return result, note
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as ex:
        result, note = 'failed', f'공식 자료 확인 실패 ({type(ex).__name__}). 공식 게시처에서 확인하세요.'
    detail = {'url': url, **({'price_source_url': PPS_PAGE} if key == 'material' else {})}
    record(con, key, result, checker, note, 'automatic', detail, published_on=publication)
    return result, note


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--db', type=Path, required=True)
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status')
    a = sub.add_parser('record'); a.add_argument('source', choices=list(SOURCES)); a.add_argument('result', choices=list(RESULTS))
    a.add_argument('--checker', required=True); a.add_argument('--note', required=True); a.add_argument('--checked-on')
    a = sub.add_parser('check-wage', help='one request to the official public list page'); a.add_argument('--checker', required=True)
    args = parser.parse_args()
    backup = migrate(args.db)
    if backup:
        print('기존 DB를 백업했습니다:', backup.name)
    with closing(base_connect(args.db)) as con:
        if args.cmd == 'record':
            record(con, args.source, args.result, args.checker, args.note, checked_on=args.checked_on)
        elif args.cmd == 'check-wage':
            print(*check_wage(con, args.checker))
        print(json.dumps(status(con), ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
