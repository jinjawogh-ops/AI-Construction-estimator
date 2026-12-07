"""Reviewed coverage and row comparison for the supported printed CAK equipment table layout."""
import hashlib
import html
import json
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

import fitz

from db_engine import PDF_HASH, dumps, stamp
from source_registry import _day, _text, calculation_version, document, require
from standard_rules import sha

SCHEMA = """
CREATE TABLE IF NOT EXISTS equipment_source_reviews (
    source_id INTEGER NOT NULL REFERENCES source_documents(doc_id),
    revision INTEGER NOT NULL, payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
    reviewer TEXT NOT NULL, note TEXT NOT NULL, stamp TEXT NOT NULL, PRIMARY KEY(source_id,revision));
CREATE TRIGGER IF NOT EXISTS equipment_sources_no_update BEFORE UPDATE ON equipment_source_reviews
BEGIN SELECT RAISE(ABORT,'immutable equipment source approval'); END;
CREATE TRIGGER IF NOT EXISTS equipment_sources_no_delete BEFORE DELETE ON equipment_source_reviews
BEGIN SELECT RAISE(ABORT,'immutable equipment source approval'); END;
CREATE TABLE IF NOT EXISTS equipment_attachment_checks (
    check_id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES source_documents(doc_id),
    payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS equipment_attachment_no_update BEFORE UPDATE ON equipment_attachment_checks
BEGIN SELECT RAISE(ABORT,'immutable attachment check'); END;
CREATE TRIGGER IF NOT EXISTS equipment_attachment_no_delete BEFORE DELETE ON equipment_attachment_checks
BEGIN SELECT RAISE(ABORT,'immutable attachment check'); END;
"""
REQUIRED_HEADER = {1:'분류번호',3:'천원',4:'손료(원)',5:'ℓ/hr',6:'주연료의%',7:'인/일'}
LAYOUT = 'cak-hourly-price-v1'
CAK = 'https://www.cak.or.kr'
POST = '/lay1/bbs/S1T43C45/A/15/view.do?article_seq='
ATTACHMENT = r'/download\.do\?uuid=([0-9a-fA-F-]{36}\.pdf)'
CAK_PUBLISHER = '대한건설협회'
# Known 2026 attachment used by existing offline approvals.
LEGACY_ATTACHMENT = {
    'publisher': CAK_PUBLISHER, 'post_id': '153566',
    'attachment_id': 'b25d1f7d-c15d-4900-9806-f5f2d26239cf.pdf',
    'attachment_name': '2026년 건설기계의 기계경비 산출표.pdf',
}
PRICE_YEAR = r'(20\d{2})(?:년도?)?(?:적용)?건설기계(?:의)?(?:기계)?경비산출표'
COEFFICIENT_YEAR = r'(20\d{2})(?:년도?)?(?:적용)?건설공사표준품셈'


def printed_period(blob, title_pattern, label):
    with fitz.open(stream=blob,filetype='pdf') as doc:
        require(len(doc)>0,f'{label} 원문 쪽을 확인할 수 없습니다.')
        cover=''.join(doc[0].get_text().split())
        evidence=''.join(''.join(doc[i].get_text().split()) for i in range(min(2,len(doc))))
    years=set(re.findall(title_pattern,cover))
    require(len(years)==1,f'{label}의 인쇄 표제에서 적용 연도를 하나로 확인할 수 없습니다.')
    year=years.pop()
    start,end=f'{year}-01-01',f'{year}-12-31'
    date_pattern=r'(20\d{2}[-.]\d{2}[-.]\d{2})'
    if '적용기간' in evidence:
        periods=set(re.findall(r'적용기간[:：]?'+date_pattern+r'[~∼–—]'+date_pattern,evidence))
        require(len(periods)==1,f'{label}에 인쇄된 적용 기간 형식을 확인하세요.')
        start,end=(_day(d.replace('.','-'),label) for d in periods.pop())
    if '적용일:' in evidence or '적용일：' in evidence:
        starts=set(re.findall(r'적용일[:：]'+date_pattern,evidence))
        require(len(starts)==1,f'{label}에 인쇄된 적용일 형식을 확인하세요.')
        start=max(start,_day(starts.pop().replace('.','-'),label))
    require(start[:4]==end[:4]==year and start<=end,f'{label} 원문에서 단일 적용 연도를 확인할 수 없습니다.')
    return {'year':year,'from':start,'until':end,'cover_page':1}


def verified_application(con,folder,blob,verification,coefficient,start,end):
    """Use printed application years. A board publication date can precede the applicable year."""
    price=printed_period(blob,PRICE_YEAR,'산출표')
    title=''.join((verification.get('attachment_name') or '').split())
    title_years=set(re.findall(PRICE_YEAR,title))
    require(not title_years or title_years=={price['year']},'공식 첨부 제목과 산출표 본문의 적용 연도가 다릅니다.')
    if coefficient==PDF_HASH:
        standard={'year':'2026','from':'2026-01-01','until':'2026-12-31','cover_page':1}
    else:
        version=calculation_version(con,coefficient)
        _, standard_blob=document(con,folder,version['doc_id'])
        standard=printed_period(standard_blob,COEFFICIENT_YEAR,'표준품셈')
        effective=version['effective_on']
        require(standard['from']<=effective<=standard['until'],'등록한 품셈 적용일이 원문 적용 기간을 벗어납니다.')
        standard['from']=effective
    require(price['year']==standard['year'],'산출표와 손료계수 품셈의 적용 연도가 다릅니다.')
    require(max(price['from'],standard['from'])<=start<=end<=min(price['until'],standard['until']),
            '산출표 적용 기간은 공식 원문과 손료계수 품셈에서 확인된 적용 기간을 벗어날 수 없습니다.')
    return {'price':price,'coefficient':standard,'published_on':verification.get('published_on')}


def fetch_public(url, limit):
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    with build_opener(NoRedirect).open(url, timeout=12) as response:
        body = response.read(limit+1)
    require(len(body)<=limit, '공개 게시처 응답 크기 한도 초과')
    return body


def attachment_check(con, folder, source_id, post_id, fetch=fetch_public):
    info,_=document(con,folder,source_id)
    require(info['kind']=='other' and info['publisher']=='대한건설협회','대한건설협회 산출표 후보를 선택하세요.')
    require(isinstance(post_id,str) and re.fullmatch(r'[0-9]{1,12}',post_id),'공식 게시물 번호를 입력하세요.')
    url=CAK+POST+post_id
    result={'state':'failed','source_id':source_id,'publisher':'대한건설협회','url':url,
            'post_id':post_id,'registered_sha256':info['sha256'],'checked_at':stamp()}
    try:
        page=html.unescape(fetch(url,2_000_000).decode('utf-8'))
        links=set(re.findall(r'href=["\']'+ATTACHMENT+r'["\']',page))
        require(len(links)==1 and re.search(r'기계\s*경비',page),'게시물에서 산출표 PDF 첨부를 하나로 확인할 수 없습니다.')
        attachment=links.pop()
        published=re.search(r'등록일</span>\s*(\d{4}-\d{2}-\d{2})',page)
        modified=re.search(r'수정일</span>\s*(\d{4}-\d{2}-\d{2})',page)
        name=re.search(re.escape(attachment)+r'[^>]*>\s*([^<]+\.pdf)\s*</a>',page,re.I)
        link=CAK+'/download.do?uuid='+attachment
        result.update(attachment_id=attachment,attachment_url=link,attachment_name=name[1].strip() if name else None,
                      published_on=published[1] if published else None,modified_on=modified[1] if modified else None)
        body=fetch(link,60_000_000)
        require(body.startswith(b'%PDF-'),'공식 첨부 응답이 PDF가 아닙니다.')
        digest=hashlib.sha256(body).hexdigest()
        result.update(downloaded_sha256=digest,state='attachment_match' if digest==info['sha256'] else 'attachment_changed')
    except (OSError, UnicodeError, ValueError) as exc:
        result['failure']=type(exc).__name__
    con.executescript(SCHEMA)
    with con:
        row=con.execute('INSERT INTO equipment_attachment_checks(source_id,payload_json,payload_sha256) VALUES(?,?,?)',
                        (source_id,dumps(result),sha(result)))
    return {**result,'check_id':row.lastrowid}


def checked_attachment(row):
    result=json.loads(row['payload_json'])
    require(result['source_id']==row['source_id'] and sha(result)==row['payload_sha256'],'첨부 검증 기록 무결성이 다릅니다.')
    return {**result,'check_id':row['check_id']}


def attachment_record(con, source_id, check_id=None, *, url=None):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='equipment_attachment_checks'").fetchone():
        return None
    sql="""SELECT * FROM equipment_attachment_checks WHERE source_id=? AND (? IS NULL OR check_id=?)
           AND (? IS NULL OR json_extract(payload_json,'$.url')=?)"""
    args=(source_id,check_id,check_id,url,url)
    row=con.execute(sql+' ORDER BY check_id DESC LIMIT 1',args).fetchone()
    return checked_attachment(row) if row else None


def attachment_timeline(con, source_id, digest, binding):
    """Interpret official observations against the approved hash, regardless of the registration checked."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='equipment_attachment_checks'").fetchone():
        return None, False
    post = binding['post_id']
    since = binding.get('check_id', 0)
    rows = con.execute("""SELECT * FROM equipment_attachment_checks
                           WHERE check_id >= ? AND json_extract(payload_json,'$.post_id')=?
                           ORDER BY check_id""", (since, post))
    name = ' '.join((binding.get('attachment_name') or '').split())
    latest, changed = None, False
    for row in rows:
        check = checked_attachment(row)
        if check['publisher'] != binding['publisher'] or check['url'] != CAK+POST+post:
            continue
        attachment = check.get('attachment_id')
        # The board parser requires a sole PDF. A stable published filename links it if its UUID rotates.
        same_name = name and ' '.join((check.get('attachment_name') or '').split()) == name
        if not (attachment and (attachment == binding.get('attachment_id') or same_name)
                or not attachment and check['source_id'] == source_id and check['state'] == 'failed'):
            continue
        observed = check.get('downloaded_sha256')
        state = 'attachment_match' if observed == digest else 'attachment_changed' if observed else 'failed'
        latest = {**check,'state':state}
        changed |= check['check_id'] > since and state == 'attachment_changed'
    return latest, changed


def publisher_verification(digest):
    from source_freshness import EQUIPMENT_2026_SHA, EQUIPMENT_NOTICE
    if digest == EQUIPMENT_2026_SHA:
        return {'state': 'known_attachment_match', 'publisher': '대한건설협회', 'url': EQUIPMENT_NOTICE}
    return {'state': 'unverified', 'publisher': None, 'url': None}


def read_rows(data, pages):
    """Read the printed rows without joining any standard coefficients or inferring missing values."""
    with fitz.open(stream=data,filetype='pdf') as doc:
        require(isinstance(pages,list) and 0<len(pages)<=35 and all(type(p) is int and 1<=p<=len(doc) for p in pages)
                and len(pages)==len(set(pages)), '산출표의 서로 다른 표 PDF 쪽을 지정하세요.')
        out = {}
        prior_page, prior_family = None, None
        for p in sorted(pages):
            tables = [t.extract() for t in doc[p-1].find_tables().tables if t.col_count==10]
            tables = [rows for rows in tables if all(
                fragment in ''.join((rows[0][i] or '').split()) for i,fragment in REQUIRED_HEADER.items())]
            require(len(tables)==1, f'PDF {p}쪽에서 장비 분류·가격·손료·연료량·운전원 열을 하나로 확인할 수 없습니다.')
            family = prior_family if prior_page == p - 1 else None
            for r, row in enumerate(tables[0][1:], 2):
                label, code, *fields = row
                if label:
                    family=''.join(label.split())
                if not code or not re.fullmatch(r'\d{4}-\d{4}',code):
                    continue
                require(code not in out, f'겹치는 장비 분류번호입니다: {code}')
                out[code]={'page':p,'table_row':r,'family_label':family if (family or '').startswith(code[:4]) else None,
                           'fields':fields}
            prior_page, prior_family = p, family
    require(out, '비교할 장비 출력 행이 없습니다.')
    return out


def approved(con, source_id, revision=None):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='equipment_source_reviews'").fetchone():
        return None
    row = con.execute('SELECT * FROM equipment_source_reviews WHERE source_id=? AND (? IS NULL OR revision=?) '
                      'ORDER BY revision DESC LIMIT 1',(source_id,revision,revision)).fetchone()
    if not row:
        return None
    result = json.loads(row['payload_json'])
    seal = {**result,'revision':row['revision'],'reviewer':row['reviewer'],'note':row['note'],'stamp':row['stamp']}
    require(result['source_id']==source_id and sha(seal)==row['payload_sha256'],
            '장비 산출표 승인 기록의 무결성이 다릅니다.')
    return {**seal,'sha256':row['payload_sha256']}


def preview(con, folder, data):
    from source_freshness import EQUIPMENT_2026_SHA
    source_id, ref_id = data.get('source_id'),data.get('reference_id')
    require(type(source_id) is int and (ref_id is None or type(ref_id) is int and ref_id != source_id),
            '원문과 비교 대상 문서를 서로 구분하세요.')
    info,blob=document(con,folder,source_id)
    require(info['kind']=='other', '기타 공식 자료에 등록된 산출표를 선택하세요.')
    mode=data.get('scope')
    require(mode in ('official','synthetic'), '공식 원문과 합성 시험본을 구분하세요.')
    official_url=''
    if mode=='official':
        official_url=_text(data.get('official_url'),'대한건설협회 공식 게시처 주소',500)
        address=urlsplit(official_url)
        host=address.hostname or ''
        require(info['publisher']=='대한건설협회' and address.scheme=='https' and not address.username
                and (host=='cak.or.kr' or host.endswith('.cak.or.kr')) and '합성' not in info['title'],
                '대한건설협회 공식 발행 표기를 확인하세요.')
    start,end=info['effective_on'],_day(data.get('effective_until'),'적용 종료일')
    require(start<=end, '산출표 적용 종료일이 시작일보다 빠릅니다.')
    pages=data.get('pages')
    rows=read_rows(blob,pages)
    changes={}
    if ref_id is not None:
        old,old_pdf=document(con,folder,ref_id)
        reviewed=approved(con,ref_id)
        require(reviewed or old['sha256']==EQUIPMENT_2026_SHA, '비교 기준에는 승인된 산출표를 선택하세요.')
        reference=read_rows(old_pdf,reviewed['pages'] if reviewed else data.get('reference_pages'))
        present_families={code[:4] for code in rows}
        prior_families={code[:4] for code in reference}
        for code in sorted(rows.keys() | reference.keys()):
            a,b=reference.get(code),rows.get(code)
            if a is None or b is None:
                included=code[:4] in present_families & prior_families
                changes[code]={'state':('added' if a is None else 'removed') if included else 'scope_review',
                               'before':a,'after':b}
            elif a['fields']!=b['fields'] or a['family_label']!=b['family_label']:
                changes[code]={'state':'changed','before':a,'after':b}
    check=attachment_record(con,source_id,url=official_url) if mode=='official' else None
    verification=publisher_verification(info['sha256'])
    if check and check['registered_sha256']==info['sha256'] and check['url']==official_url:
        verification=check
    coefficient=data.get('coefficient_sha256') or PDF_HASH
    if coefficient!=PDF_HASH:
        calculation_version(con,coefficient)
    payload={'source_id':source_id,'document_hash':info['sha256'],'title':info['title'],'version':info['version'],
             'official_url':official_url,'scope':mode,'effective_on':start,'effective_until':end,
             'publisher_verification':verification,
             'layout':LAYOUT,'pages':sorted(pages),'coefficient_sha256':coefficient,'reference_id':ref_id,
             'rows_sha256':sha(rows),'codes':sorted(rows),
             'printed_units':{'price':'천원','hourly':'원','fuel':'L/h','operator':'인/일'}}
    if mode=='official' and verification['state']=='attachment_match':
        payload['application']=verified_application(con,folder,blob,verification,coefficient,start,end)
    return {'payload':payload,'confirm_sha256':sha({'payload':payload,'changes':changes}),'changes':changes}


def handle(con, folder, path, data):
    if path.endswith('-attachment'):
        return attachment_check(con,folder,data.get('source_id'),data.get('post_id'))
    con.executescript(SCHEMA)
    result=preview(con,folder,data)
    if path.endswith('-preview'):
        return result
    p=result['payload']
    require(path.endswith('-approve') and p['scope']=='official' and data.get('confirm_sha256')==result['confirm_sha256']
            and data.get('confirmed') is True, '공식 원문·비교·적용 기간을 대조한 승인만 등록할 수 있습니다.')
    who,note=_text(data.get('reviewer'),'검토자',100),_text(data.get('note'),'원문과 적용 기간 대조 근거',1000)
    require(who.casefold() not in {'ai','auto','system','gemini','exaone','claude','codex','gpt'},
            '사람 검토자 이름이 필요합니다.')
    with con:
        con.execute('BEGIN IMMEDIATE')
        prior=approved(con,p['source_id'])
        n=prior['revision']+1 if prior else 1
        now=stamp()
        fingerprint=sha({**p,'revision':n,'reviewer':who,'note':note,'stamp':now})
        con.execute('INSERT INTO equipment_source_reviews VALUES (?,?,?,?,?,?,?)',
                    (p['source_id'],n,dumps(p),fingerprint,who,note,now))
    return {'source':approved(con,p['source_id'],n)}
