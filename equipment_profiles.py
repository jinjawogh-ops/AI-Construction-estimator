"""Reviewed, immutable ownership inputs for the supported CAK equipment tables."""
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

import fitz

from db_engine import PDF_HASH, dumps, stamp
from machine_cost import hourly_rate
from source_freshness import EQUIPMENT_2026_SHA
from source_registry import document, require, _text
from standard_pipe_layout import _lines
from equipment_source_review import (LEGACY_ATTACHMENT, approved as approved_source, attachment_record,
                                     attachment_timeline, read_rows, verified_application)
from ai_assist.evidence import compact, value_of

SCHEMA = """
CREATE TABLE IF NOT EXISTS equipment_profiles (
  profile_key TEXT NOT NULL, revision INTEGER NOT NULL, source_id INTEGER NOT NULL REFERENCES source_documents(doc_id),
  profile_json TEXT NOT NULL, profile_sha256 TEXT NOT NULL, reviewer TEXT NOT NULL, note TEXT NOT NULL, approved_at TEXT NOT NULL,
  PRIMARY KEY(profile_key,revision));
CREATE TRIGGER IF NOT EXISTS equipment_profiles_update BEFORE UPDATE ON equipment_profiles BEGIN SELECT RAISE(ABORT,'immutable equipment profile'); END;
CREATE TRIGGER IF NOT EXISTS equipment_profiles_delete BEFORE DELETE ON equipment_profiles BEGIN SELECT RAISE(ABORT,'immutable equipment profile'); END;
"""
SOURCE_DATE = '2026-01-08'
SOURCE_END = '2026-12-31'
FAMILIES = {'0101': ('불도저(무한궤도)',[4],285,1,'ton','불도저'),
            '0102': ('불도저(타이어)',[4],285,2,'ton','불도저'),
            '0201': ('굴착기(무한궤도)',[4],286,1,'㎥','굴착기'),
            '0211': ('굴착기(타이어)',[5],286,2,'㎥','굴착기'),
            '0301': ('로더(무한궤도)',[5,6],288,0,'㎥','로더'),
            '0302': ('로더(타이어)',[6],288,1,'㎥','로더'),
            '0602': ('덤프트럭',[6,7],289,3,'ton','덤프트럭'),
            '2101': ('크레인(무한궤도)',[8,9],292,2,'ton','기중기'),
            '2104': ('크레인(타이어)',[9,10],293,0,'ton','기중기'),
            '2502': ('지게차',[11],295,4,'ton','지게차'),
            '0121': ('습지불도저',[4],286,0,'ton','불도저'),
            '0221': ('습지굴착기(무한궤도)',[5],286,3,'㎥','굴착기'),
            '0406': ('스크레이퍼(자주식)',[6],288,2,'㎥','스크레이퍼'),
            '1209': ('탠덤롤러(진동자주식)',[7],290,3,'ton','롤러'),
            '1306': ('진동롤러(자주식)',[8],291,1,'ton','롤러'),
            '0502': ('모터그레이더(일반용)',[6],289,1,'m','모터그레이더'),
            '0503': ('모터그레이더(사리도)',[6],289,2,'m','모터그레이더'),
            '1106': ('머캐덤롤러(자주식)',[7],290,1,'ton','롤러'),
            '1206': ('탠덤롤러(자주식)',[7],290,2,'ton','롤러'),
            '5205': ('공기압축기(이동식)',[17],308,1,'㎥/min','공기압축기'),
            '7505': ('발전기',[22],319,2,'㎾','발전기'),
            '4205': ('콘크리트믹서',[13],300,0,'㎥','콘크리트믹서'),
            '1506': ('양족식롤러(자주식)',[8],291,3,'ton','롤러')}
ADDED_ROWS = {'0201': (12,20,40,60,70,80,100,120,200), '0211': (18,60,80,100),
              '0301': (57,76,95,115,134,153,172,287), '0602': (25,45,60,80,105,150,200,240,320),
              '2101': (10,15,20,25,30,35,40,50,70,80,100,150,220,280,300),
              '2104': (10,15,20,25,30,35,40,45,50,60,70,80,100,130,160,200,220,250,300),
              '2502': (20,25,35,50,75),
              '0121': (4,13), '0221': (40,70), '0406': (54,115,161,206), '1209': (1,2,4,6,7,8,13),
              '1306': (25,44,60,100,120), '1506': (11,12,15,19,25,30,32,37),
              '0502': (36,), '0503': (36,), '1106': (10,12,15), '1206': (8,10,14),
              '5205': (35,71,103,170,210,255), '7505': (25,50,100),
              '4205': (10,17,20,30,40,45)}
VERIFIED_CODES = frozenset(('0101-0007', '0101-0010', '0101-0012', '0101-0019', '0101-0032',
                            '0102-0015', '0102-0028', '0102-0033',
                            '0302-0025','0302-0057','0302-0095','0302-0134','0302-0172',
                            '0302-0229','0302-0287','0302-0350','0302-0500')) | {
                                f'{family}-{n:04}' for family, values in ADDED_ROWS.items() for n in values}


def signed(value):
    return hashlib.sha256(dumps(value).encode('utf-8')).hexdigest()


def printed_number(raw):
    value, unit=value_of(raw or '')
    require(value is not None and unit is None and Decimal(value)>=0,'산출표 수치 또는 천 단위 표기가 모호합니다.')
    return value


def mixer_operator(machinery, general, spec):
    require('콘크리트믹서(0.55m3이상)' in machinery and '소형믹서' in general,
            '콘크리트 믹서의 운전원 구분 경계 근거가 다릅니다.')
    return '건설기계운전사' if spec>=Decimal('0.55') else '일반기계운전사'


def attachment_status(con, source_id, digest, approval_check_id=None):
    binding = attachment_record(con,source_id,approval_check_id) if approval_check_id else (
        LEGACY_ATTACHMENT if digest == EQUIPMENT_2026_SHA else None)
    latest, changed = attachment_timeline(con,source_id,digest,binding) if binding else (None,False)
    state=latest['state'] if latest else 'offline_known' if binding == LEGACY_ATTACHMENT else 'unverified'
    if state=='failed':
        reason='공식 첨부 최신 확인에 실패했습니다. 게시물에서 다시 확인할 때까지 신규 계산을 보류합니다.'
        if changed:
            reason+=' 이전에 확인된 첨부 변경으로 재검토 및 새 개정 승인도 필요합니다.'
    elif changed:
        reason='공식 첨부가 승인 이후 변경됐습니다. 첨부를 재확인하고 참고 검토 및 새 프로필 개정을 승인하세요.'
    elif state=='unverified':
        reason='승인 당시 공식 첨부 기록을 확인할 수 없습니다.'
    else:
        reason=None
    return {'state':state,'checked_at':latest.get('checked_at') if latest else None,
            'reapproval_required':changed,'blocking_reason':reason}


def preview(server, con, data):
    require(type(data.get('source_id')) is int,'등록한 대한건설협회 원문 문서 번호를 입력하세요.')
    metadata, raw = document(con, server.data, data['source_id'])
    legacy=metadata['sha256']==EQUIPMENT_2026_SHA
    revision=approved_source(con,metadata['doc_id']) if not legacy or attachment_status(con,metadata['doc_id'],metadata['sha256'])['reapproval_required'] else None
    verification=revision.get('publisher_verification',{}) if revision else {}
    if revision or not legacy:
        require(verification.get('state')=='attachment_match'
                and verification==attachment_record(con,metadata['doc_id'],verification['check_id'])
                and verification['downloaded_sha256']==metadata['sha256'],
                '공식 첨부 해시 일치 및 해당 산출표의 참고 검토 기록이 필요합니다.')
    freshness=attachment_status(con,metadata['doc_id'],metadata['sha256'],verification.get('check_id'))
    require(not freshness['blocking_reason'],freshness['blocking_reason'])
    if revision:
        require(not legacy or revision['coefficient_sha256']==PDF_HASH,'기존 2026 산출표의 고정 품셈 원문과 다릅니다.')
        verified_application(con,server.data,raw,verification,revision['coefficient_sha256'],
                             revision['effective_on'],revision['effective_until'])
    code = data.get('code')
    require(isinstance(code,str) and code in VERIFIED_CODES,
            '지원 목록에서 검증된 장비 분류번호를 선택하세요.')
    family, sub = code.split('-')
    label, default_pages, coefficient_page, pos, spec_unit, operator_keyword = FAMILIES[family]
    rows=read_rows(raw,revision['pages'] if revision else default_pages)
    if revision:
        from standard_rules import sha
        require(sha(rows)==revision['rows_sha256'],'검토 당시 산출표 행과 다릅니다.')
    row=rows.get(code)
    require(row and row['family_label']==family+label,'산출표 분류번호와 기종 머리글이 일치하지 않습니다.')
    price_page, price_row=row['page'],row['table_row']
    spec,price,listed,litres,misc,count,helper,chief=row['fields']
    fuel='경유'
    fuel_row=None
    if family=='4205':
        fuel_rows=sorted((r for r in rows.values() if r['family_label']==row['family_label'] and
                          r['page']==price_page and r['table_row']<=price_row),key=lambda r:r['table_row'])
        for r in fuel_rows:
            mark=re.fullmatch(r'(휘발유|〃)\s*(\d+(?:\.\d+)?)',r['fields'][3])
            require(mark and (mark[1]=='휘발유' or fuel_row),'콘크리트 믹서 연료 종류의 원문 반복 표기를 확인할 수 없습니다.')
            if mark[1]=='휘발유':
                fuel,fuel_row='휘발유',r['table_row']
            litres=mark[2]
    if family in ('1106','1206'):
        size=re.fullmatch(r'(\d+)~\s*(\d+)'+re.escape(spec_unit),spec)
    else:
        size = re.fullmatch(r'(\d+(?:\.\d+)?)'+re.escape(spec_unit)
                            +(r'(?:\(버킷용량\s*(\d+(?:\.\d+)?)㎥\))?' if family=='2101' else
                              r'\s*\(일반용\)' if family=='0502' else ''),spec)
    require(isinstance(data.get('spec'),str) and compact(spec)==compact(data['spec']) and size
            and helper==chief=='-' and count=='1','산출표 규격·인력 범위가 다릅니다.')
    rated_spec=(tuple(map(Decimal,size.groups())) if family in ('1106','1206') else Decimal(size[1]))
    require(family!='4205' or rated_spec<Decimal('0.55'),'콘크리트 믹서는 검증된 0.55㎥ 미만 규격만 지원합니다.')
    fuel_page,operator_page=2,221
    coefficient_hash=PDF_HASH if legacy else revision['coefficient_sha256']
    base_path=server.pdf
    if not legacy:
        from source_registry import version_paths
        base_path,_=version_paths(server,con,coefficient_hash)
        coefficient_page,table_number,operator_page,fuel_page=(data.get(k) for k in
            ('coefficient_page','coefficient_table','operator_page','fuel_page'))
        require(all(type(x) is int and x>0 for x in (coefficient_page,table_number,operator_page,fuel_page)),
                '개정 자료의 계수 표와 운전원·연료 근거 쪽을 지정하세요.')
        pos=table_number-1
    with fitz.open(stream=raw,filetype='pdf') as printed:
        require(fuel_page<=len(printed) and '주연료란에휘발유또는중유로표시되지아니한것은경유' in compact(printed[fuel_page-1].get_text()),
                '산출표의 주연료 종류를 확인할 수 없습니다.')
    base=base_path.read_bytes()
    require(hashlib.sha256(base).hexdigest()==coefficient_hash,'장비 손료계수 원문 SHA-256 불일치')
    with fitz.open(stream=base,filetype='pdf') as doc:
        require(max(coefficient_page,operator_page)<=len(doc),'품셈 근거 쪽 범위가 다릅니다.')
        page=doc[coefficient_page-1]
        tables=page.find_tables().tables
        require(pos<len(tables) and tables[pos].row_count>=3 and tables[pos].col_count==11,'지원하는 계수 표 구조를 찾을 수 없습니다.')
        table=tables[pos]
        head=table.extract()
        tight=lambda value: ''.join((value or '').split())
        require(tight(head[0][1])==f'규격({spec_unit})' and tight(head[0][2])=='내용시간'
                and tight(head[0][3])=='연간표준가동시간'
                and '시간당(10-7)'==tight(head[0][7]) and [tight(v) for v in head[1][7:10]]==
                ['상각비계수','정비비계수','관리비계수'],'품셈의 개별 손료계수 열이 다릅니다.')
        require(all(table.rows[2].cells[j] for j in (0,1,2,3,7,8,9,10)),'계수 표의 필수 열을 확인할 수 없습니다.')
        cols=[_lines(page,table.rows[2].cells[j]) for j in (0,1,2,7,8,9,10,3)]
        bucket_lines=[]
        if family=='2101':
            bucket_lines=[line for line in cols[1] if re.fullmatch(r'\(\d+(?:\.\d+)?\)',line[1])]
            cols[1]=[line for line in cols[1] if line not in bucket_lines]
        require(cols[0] and len({len(c) for c in cols})==1 and cols[0][0][1].startswith(family+'-'),'계수 행·기종 범위가 다릅니다.')
        def same_size(value):
            if isinstance(rated_spec,tuple):
                span=re.fullmatch(r'(\d+)\s*[~∼]\s*(\d+)',value)
                return span is not None and tuple(map(Decimal,span.groups()))==rated_spec
            return Decimal(printed_number(value))==rated_spec
        matches=[(n,r) for n,r in enumerate(zip(*cols)) if r[0][1] in (code,sub) and same_size(r[1][1])]
        require(len(matches)==1,'품셈 분류번호와 규격 행이 일치하지 않습니다.')
        n,row=matches[0]
        require(all(abs(r[0]-row[0][0])<=3 for r in row),'품셈 개별 계수의 인쇄 행이 다릅니다.')
        if family=='2101':
            buckets=[Decimal(line[1][1:-1]) for line in bucket_lines if 0 < line[0]-row[0][0] <= 13
                     and (n+1==len(cols[0]) or line[0]<cols[0][n+1][0])]
            require(buckets==([Decimal(size[2])] if size[2] else []),'궤도 크레인의 인쇄 버킷 규격이 다릅니다.')
        service_hours=printed_number(row[2][1])
        annual_hours=printed_number(row[7][1])
        require(all(x.isdecimal() and int(x)>0 for x in (service_hours,annual_hours)),
                '내용시간과 연간 표준가동시간은 양의 인쇄 시간 값이어야 합니다.')
        raw_coefficients=[printed_number(r[1]) for r in row[3:7]]
        require(all(x.isdecimal() for x in raw_coefficients),'개별 손료계수 또는 합계의 표기가 정수가 아닙니다.')
        dep,maint,mgmt,printed_sum=map(int,raw_coefficients)
        operators=compact(doc[operator_page-1].get_text()).split('5.운전사의구분',1)[-1].split('6.운전사노임',1)[0]
        machinery, marker, commerce=operators.partition('화물차운전사')
        general=operators.partition('일반기계운전사')[2]
        require(marker and '건설기계운전사' in machinery and operator_keyword in (general if family=='7505' else machinery),
                '운전원 직종의 원문 근거가 없습니다.')
        operator='일반기계운전사' if family=='7505' else '건설기계운전사'
        if family=='4205':
            operator=mixer_operator(machinery,general,rated_spec)
        if family=='5205':
            require('2.83㎥/min이상' in machinery.replace('m3','㎥') and rated_spec>=Decimal('2.83'),
                    '건설기계운전사 적용 압축기 범위가 다릅니다.')
        if family=='0602':
            require('덤프트럭(12ton이상)' in machinery and '12ton미만의덤프트럭' in commerce,
                    '덤프트럭 운전직종의 중량 경계 근거가 다릅니다.')
            if rated_spec<12:
                operator='화물차운전사'
    price=printed_number(price)
    rate,_,_=hourly_rate(Decimal(price)*1000,Decimal(dep+maint+mgmt),-7)
    require(dep+maint+mgmt==printed_sum and rate==Decimal(printed_number(listed)),'공식 시간당 손료와 개별 계수 계산이 다릅니다.')
    require(Decimal(printed_number(litres))>0,'공식 연료량 단위가 다릅니다.')
    printed_number(misc)
    active_on=revision['effective_on'] if revision else SOURCE_DATE
    fields={'equipment_spec':f'{label} {spec} ({code})','data_kind':'official','acquisition_value':price,'acquisition_unit':'천원',
            'coefficient_exponent':-7,'depreciation_coefficient':str(dep),'maintenance_coefficient':str(maint),
            'management_coefficient':str(mgmt),'fuel_unit':'L','fuel_type':fuel,'litres_per_hour':litres,'misc_percent':misc,
            'misc_on_fuel':True,'operator_role':operator,'operator_count':count,
            'source_date':active_on,'source':f'대한건설협회 산출표 PDF {price_page}쪽 표 1 행 {price_row} ({metadata["sha256"]}) · 표준품셈 PDF {coefficient_page}쪽 표 {pos+1} 행 {n+1} ({coefficient_hash})',
            'misc_basis':f'대한건설협회 산출표 PDF {price_page}쪽 표 1 행 {price_row} · 주연료비 비율'}
    result={'key':f'{code}/{spec}','code':code,'spec':spec,'name':label,'source_id':metadata['doc_id'],
            'sources':[{'sha256':metadata['sha256'],'page':price_page,'table':1,'row':price_row},
                       {'sha256':coefficient_hash,'page':coefficient_page,'table':pos+1,'row':n+1,'operator_page':operator_page}],
            'hourly_krw':int(rate),'effective_on':active_on,'effective_until':revision['effective_until'] if revision else SOURCE_END,'editable':fields,
            'service_time':{'value':service_hours,'unit':'hr','column':3},
            'annual_operation':{'value':annual_hours,'unit':'hr','column':4},'fuel_source_page':fuel_page}
    if fuel_row:
        result.update(fuel_source_page=price_page,fuel_source_row=fuel_row)
    if revision:
        result.update(source_review_revision=revision['revision'],source_review_sha256=revision['sha256'],
                      attachment_check_id=verification['check_id'])
    if family=='0302':
        del fields['fuel_type']  # The published row gives litres/hour, without the fuel name.
        result['fuel_confirmation']='산출표의 주연료 단위는 L/h입니다. 실제 장비의 연료 종류와 그 근거를 별도로 확인하세요.'
    return result


def unpack(row):
    p=json.loads(row['profile_json'])
    revision_meta={k:row[k] for k in ('revision','reviewer','note','approved_at')}
    require(p['key']==row['profile_key'] and p['source_id']==row['source_id']
            and signed({'profile':p,**revision_meta})==row['profile_sha256'],
            '장비 프로필 무결성이 다릅니다.')
    return {**p,**revision_meta,'sha256':row['profile_sha256']}


def validate_line(con,line,day,document_hash):
    ref=line.get('equipment_profile')
    if ref is None:
        source=''.join(str(line.get('source','')).split()).casefold()
        if line.get('kind')=='machine_ownership' and (line.get('data_kind')=='official'
            or EQUIPMENT_2026_SHA in source or '건설기계경비산출표' in source
            or '산출표' in source and '대한건설협회' in source):
            raise ValueError('공식 장비 산출표의 적용 기간과 원문을 확인할 수 있는 승인 프로필 개정을 연결하세요. 별도 수기 근거는 자료 구분에서 따로 선택합니다.')
        return
    require(line.get('kind')=='machine_ownership' and isinstance(ref,dict) and type(ref.get('revision')) is int
            and isinstance(ref.get('key'),str),'장비 프로필 식별자가 잘못되었습니다.')
    require(con.execute("SELECT 1 FROM sqlite_master WHERE name='equipment_profiles'").fetchone(),'등록된 장비 프로필이 없습니다.')
    row=con.execute('SELECT * FROM equipment_profiles WHERE profile_key=? AND revision=?',(ref['key'],ref['revision'])).fetchone()
    require(row,'선택한 장비 프로필 개정을 찾을 수 없습니다.')
    p=unpack(row)
    require(p['effective_on'] <= day <= p.get('effective_until',SOURCE_END), '설계 기준일이 승인 산출표의 적용 기간을 벗어납니다.')
    require(document_hash == p['sources'][1]['sha256'], '설계 원문과 장비 프로필의 손료계수 원문 SHA-256이 다릅니다.')
    require(ref.get('sha256')==p['sha256'] and
            all(type(line.get(k)) is type(v) and line[k]==v for k,v in p['editable'].items()),
            '승인 프로필과 입력값이 다릅니다. 프로필을 다시 선택하세요.')
    folder=Path(con.execute('PRAGMA database_list').fetchone()[2]).parent
    metadata,raw=document(con,folder,p['source_id'])
    require(metadata['sha256']==p['sources'][0]['sha256'],'산출표 원문 해시가 다릅니다.')
    check=None
    if metadata['sha256']!=EQUIPMENT_2026_SHA or p.get('attachment_check_id'):
        check=attachment_record(con,p['source_id'],p.get('attachment_check_id'))
        require(p.get('attachment_check_id') and check and check['state']=='attachment_match'
                and check['downloaded_sha256']==metadata['sha256'],
                '이 프로필이 승인된 공식 첨부 기록을 찾을 수 없습니다.')
    if check or 'source_review_revision' in p:
        review=approved_source(con,p['source_id'],p['source_review_revision'])
        require(review and review['sha256']==p['source_review_sha256'] and review['document_hash']==metadata['sha256']
                and review['publisher_verification']==check and review['coefficient_sha256']==document_hash
                and (review['effective_on'],review['effective_until'])==(p['effective_on'],p['effective_until']),
                '장비 프로필이 연결한 산출표 승인 개정과 원문이 다릅니다.')
        verified_application(con,folder,raw,check,document_hash,p['effective_on'],p['effective_until'])
    freshness=attachment_status(con,p['source_id'],p['sources'][0]['sha256'],p.get('attachment_check_id'))
    require(not freshness['blocking_reason'],freshness['blocking_reason'])
    return p


def handle(server,con,path,data):
    con.executescript(SCHEMA)
    if path=='/api/equipment-profile-list':
        profiles=[unpack(r) for r in con.execute('SELECT * FROM equipment_profiles ORDER BY profile_key,revision DESC')]
        statuses={}
        for p in profiles:
            key=(p['source_id'],p['sources'][0]['sha256'],p.get('attachment_check_id'))
            if key not in statuses:
                statuses[key]=attachment_status(con,*key)
            p['attachment_status']=statuses[key]
        return {'profiles':profiles,
                'supported':{key:{'name':v[0],'codes':sorted(c for c in VERIFIED_CODES if c.startswith(key))}
                             for key,v in FAMILIES.items()}}
    if path.startswith('/api/equipment-profile-source-'):
        from equipment_source_review import handle as source_review
        return source_review(con,server.data,path,data)
    p=preview(server,con,data)
    digest=signed(p)
    if path=='/api/equipment-profile-preview':
        old=con.execute('SELECT * FROM equipment_profiles WHERE profile_key=? ORDER BY revision DESC LIMIT 1',(p['key'],)).fetchone()
        previous=unpack(old) if old else None
        changes={}
        if previous:
            before,after=previous['editable'],p['editable']
            changes={k:{'before':before.get(k),'after':after.get(k)} for k in sorted(before.keys()|after.keys())
                     if before.get(k)!=after.get(k)}
            for key in ('effective_on','effective_until','hourly_krw','annual_operation','service_time'):
                if previous.get(key)!=p.get(key):
                    changes[key]={'before':previous.get(key),'after':p.get(key)}
        return {'profile':p,'sha256':digest,'changes':changes}
    require(path=='/api/equipment-profile-approve' and data.get('confirm_sha256')==digest and data.get('profile')==p,
            '확인한 장비 원문 및 개별 계수와 승인값이 다릅니다.')
    if 'attachment_check_id' in p:
        require(data.get('confirmed') is True,'개정 산출표와 품셈 근거를 직접 대조했음을 확인하세요.')
    who=_text(data.get('reviewer'),'검토자',100)
    require(who.casefold() not in {'ai','auto','system','gemini','exaone','claude','codex','gpt'} and
            not who.casefold().startswith(('test','auto','gpt')),'사람 검토자 이름이 필요합니다.')
    note=_text(data.get('note'),'장비 대조 기록',1000)
    with con:
        con.execute('BEGIN IMMEDIATE')
        freshness=attachment_status(con,p['source_id'],p['sources'][0]['sha256'],p.get('attachment_check_id'))
        require(not freshness['blocking_reason'],freshness['blocking_reason'])
        revision=con.execute('SELECT COALESCE(MAX(revision),0)+1 FROM equipment_profiles WHERE profile_key=?',(p['key'],)).fetchone()[0]
        approved_at=stamp()
        revision_meta={'revision':revision,'reviewer':who,'note':note,'approved_at':approved_at}
        fingerprint=signed({'profile':p,**revision_meta})
        con.execute('INSERT INTO equipment_profiles VALUES (?,?,?,?,?,?,?,?)',(p['key'],revision,p['source_id'],dumps(p),fingerprint,who,note,approved_at))
    return {'profile':{**p,**revision_meta,'sha256':fingerprint}}
