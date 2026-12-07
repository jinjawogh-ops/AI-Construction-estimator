"""v0.3 proof: pinned labor rates, per-role aggregation, source-traced local calculation.
No indirect costs, fees, materials, equipment pricing or final contract amount.
"""
from __future__ import annotations
import argparse, hashlib, json, re, sqlite3, unicodedata
from collections import defaultdict
from contextlib import closing
from datetime import date
from decimal import Decimal as D, localcontext, ROUND_HALF_UP, ROUND_DOWN, InvalidOperation
from pathlib import Path
from db_engine import connect as base_connect, seed, evaluate, PDF_HASH, BASE, stamp, dumps

ENGINE='0.3.0-test'
SEED_HASH='961e66c6e97807c6b5a77a7a824cc1afe8af61f2f04c9abb87a6fe076ebc5640'
POLICY='template-round-row-4-sum-role-int-v1'
SCHEMA='''
CREATE TABLE IF NOT EXISTS wage_versions (
 version_id TEXT PRIMARY KEY, effective_date TEXT NOT NULL,
 review_status TEXT NOT NULL CHECK(review_status IN ('public_text_reviewed_test','user_reviewed')),
 payload_json TEXT NOT NULL, registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS labor_runs (
 run_id INTEGER PRIMARY KEY, wage_version_id TEXT REFERENCES wage_versions(version_id),
 document_hash TEXT NOT NULL REFERENCES documents(sha256),
 input_json TEXT NOT NULL, result_json TEXT NOT NULL, engine_version TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS wage_immutable_update BEFORE UPDATE ON wage_versions
BEGIN SELECT RAISE(ABORT,'wage version immutable'); END;
CREATE TRIGGER IF NOT EXISTS wage_immutable_delete BEFORE DELETE ON wage_versions
BEGIN SELECT RAISE(ABORT,'wage version immutable'); END;
CREATE TRIGGER IF NOT EXISTS labor_run_immutable_update BEFORE UPDATE ON labor_runs
BEGIN SELECT RAISE(ABORT,'labor snapshot immutable'); END;
CREATE TRIGGER IF NOT EXISTS labor_run_immutable_delete BEFORE DELETE ON labor_runs
BEGIN SELECT RAISE(ABORT,'labor snapshot immutable'); END;
'''

def connect(path):
    con=base_connect(path); con.executescript(SCHEMA); return con

def norm_role(s):
    # Whitespace and Unicode normalization ONLY. No fuzzy or plant/general equivalence.
    return ''.join(unicodedata.normalize('NFKC',s).split()).casefold()

def nonempty(v,field):
    if not isinstance(v,str) or not v.strip(): raise ValueError('required: '+field)
    return v.strip()

def iso(s):
    if not isinstance(s,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',s): raise ValueError('date must be YYYY-MM-DD')
    return date.fromisoformat(s)

def version_id(payload):
    return hashlib.sha256(dumps(payload).encode('utf-8')).hexdigest()

def register_wages(con,payload,*,reviewed=False,seed_only=False):
    if not isinstance(payload,dict): raise ValueError('wage dataset must be object')
    p=json.loads(dumps(payload))
    for k in ('publisher','title','source_url','evidence_note'): nonempty(p.get(k),k)
    eff=iso(p.get('effective_date')); checked=iso(p.get('checked_as_of'))
    if checked<eff: raise ValueError('checked_as_of before effective_date')
    if seed_only:
        # Only the exact bundled dataset can use the public-text test designation.
        known=json.loads((BASE/'wage_seed_2026H2.json').read_text(encoding='utf-8'))
        if p!=known or version_id(p)!=SEED_HASH or p.get('review_status')!='public_text_reviewed_test': raise ValueError('not the bundled reference wage set')
    else:
        if reviewed is not True: raise ValueError('manual import requires explicit source review confirmation')
        p['review_status']='user_reviewed'
    rows=p.get('rates')
    if not isinstance(rows,list) or not rows: raise ValueError('rates must be a nonempty list')
    names=set();codes=set()
    for r in rows:
        if not isinstance(r,dict): raise ValueError('rate row must be object')
        code=nonempty(r.get('code'),'code'); name=norm_role(nonempty(r.get('name'),'name'))
        if code in codes or name in names: raise ValueError('duplicate wage code or normalized name')
        codes.add(code);names.add(name)
        nonempty(r.get('evidence'),'evidence')
        if type(r.get('hours_per_day')) is not int or r['hours_per_day'] not in (6,8): raise ValueError('invalid daily-hour basis')
        v=r.get('krw_per_day'); flag=r.get('flag')
        if flag not in ('normal','limited_sample','unreported'): raise ValueError('unknown rate flag')
        if flag=='unreported':
            if v is not None: raise ValueError('unreported rate must be null')
        elif type(v) is not int or v<=0: raise ValueError('positive integer KRW/day required')
    p['rates']=sorted(rows,key=lambda r:r['code'])
    vid=version_id(p)
    with con:
        con.execute('INSERT OR IGNORE INTO wage_versions VALUES (?,?,?,?,?)',(vid,p['effective_date'],p['review_status'],dumps(p),stamp()))
        if con.execute('SELECT payload_json FROM wage_versions WHERE version_id=?',(vid,)).fetchone()[0]!=dumps(p): raise ValueError('wage record mismatch')
    return vid

def seed_wages(con):
    return register_wages(con,json.loads((BASE/'wage_seed_2026H2.json').read_text(encoding='utf-8')),seed_only=True)

def read_version(row):
    p=json.loads(row['payload_json'])
    if version_id(p)!=row['version_id'] or p['effective_date']!=row['effective_date'] or p['review_status']!=row['review_status']:
        raise ValueError('wage version integrity mismatch')
    return p

def select_wages(con,design_date,chosen=None,reason=None):
    day=iso(design_date)
    rows=con.execute('SELECT * FROM wage_versions WHERE effective_date<=? ORDER BY effective_date DESC,version_id',(design_date,)).fetchall()
    if not rows: return None,None,['해당 설계기준일에 적용할 등록 노임단가 없음'],[]
    latest=rows[0]['effective_date']
    candidates=[r for r in rows if r['effective_date']==latest]
    if chosen:
        row=next((r for r in rows if r['version_id']==chosen),None)
        if row is None:return None,None,['선택한 노임 버전이 없거나 설계기준일보다 늦음'],[]
        if row['effective_date']!=latest and not (isinstance(reason,str) and reason.strip()):return None,None,['구버전 수동 선택 사유 필요'],[]
    elif len(candidates)!=1:
        return None,None,['동일 적용일의 등록 버전이 여러 개임: 버전 명시 필요'],[r['version_id'] for r in candidates]
    else:row=candidates[0]
    return row['version_id'],read_version(row),[],[]

def money(v):
    return int(v.to_integral_value(rounding=ROUND_DOWN))

def role_mapping(m,byname):
    """TASK-010G: a source role with no published wage of the same name, linked by the supervisor with a basis to a published
    role or to a separate daily wage. -> (wage row, mapping record, reason it cannot be used)."""
    if not isinstance(m,dict) or m.get('confirmed') is not True or not isinstance(m.get('basis'),str) or len(m['basis'].strip())<5:
        return None,None,'원문 직종 수동 연결의 근거(5자 이상)와 확인이 필요합니다.'
    applied=m.get('applied_role'); manual=m.get('krw_per_day')
    if bool(applied)==bool(manual not in (None,'')):return None,None,'수동 연결은 적용 직종 또는 별도 노임 중 하나만 지정합니다.'
    record={'source_role':m.get('source_role'),'basis':m['basis'].strip()}
    if applied:
        r=byname.get(norm_role(str(applied)))
        if r is None:return None,None,f'연결할 직종({applied})이 선택한 노임 자료에 없습니다.'
        return r,{**record,'applied_role':r['name'],'applied_code':r['code']},None
    try:v=int(str(manual))
    except ValueError:return None,None,'별도 노임은 원/일 양의 정수입니다.'
    if v<=0 or str(v)!=str(manual).strip():return None,None,'별도 노임은 원/일 양의 정수입니다.'
    return ({'code':'manual','name':f"{m.get('source_role')} (별도 노임)",'krw_per_day':v,'hours_per_day':8,'flag':'manual','evidence':'수동 연결 별도 노임: '+record['basis']},
            {**record,'krw_per_day':v},None)

def evaluate_labor(con,data):
    if not isinstance(data,dict):raise ValueError('project input must be object')
    design_date=nonempty(data.get('design_date'),'design_date'); iso(design_date)
    digest=data.get('document_hash',PDF_HASH)
    doc_version=None
    if digest!=PDF_HASH:
        from source_registry import calculation_version
        doc_version=calculation_version(con,digest)
        if iso(design_date)<iso(doc_version['effective_on']):raise ValueError('선택한 원문 시행일 전 설계에는 적용할 수 없습니다.')
    items=data.get('items')
    if not isinstance(items,list) or not items:raise ValueError('items must be nonempty list')
    # All items share the same exact PDF and wage version in this proof.
    vid,wages,blockers,choices=select_wages(con,design_date,data.get('wage_version_id'),data.get('wage_override_reason'))
    wage_blockers=list(blockers)
    byname={norm_role(r['name']):r for r in wages['rates']} if wages else {}
    accept=data.get('accepted_limited_codes',[])
    if not isinstance(accept,list) or any(not isinstance(v,str) for v in accept): raise ValueError('accepted_limited_codes must be list of strings')
    maps=data.get('role_mappings',[])
    if not isinstance(maps,list) or len(maps)>50 or any(not isinstance(m,dict) or not isinstance(m.get('source_role'),str) for m in maps): raise ValueError('role_mappings must be list of objects')
    mapping={norm_role(m['source_role']):m for m in maps}
    records=[]; labor_rows=[]; equip=[]; groups=defaultdict(lambda:D(0)); missing=[]; separate=[]
    from small_quantity import APPLY, COMPOSITE, MIXED, GROUP_HOLD, hold, mixed_scaffold_review
    from duplicate_scope import inspect, reviews
    saved=reviews(data.get('duplicate_reviews', {}))
    evaluated=[]; daily_groups=defaultdict(list)
    for i,item in enumerate(items,1):
        if not isinstance(item,dict):raise ValueError('item must be object')
        work=nonempty(item.get('work_name'),'work_name')
        result=None
        if item.get('direct_quote') is None:
            result=evaluate(con,digest,work,item.get('answers'))
            code=result['code']
            if code and (code.startswith('2-7-') or any('daily_output' in r for r in result['resources'])):
                family='2-7' if code.startswith('2-7-') else code
                phases={r['phase'] for r in result['resources'] if 'daily_output' in r}
                if not phases:
                    phase=item['answers'].get('phase')
                    phases={'install','remove'} if phase=='both' else {phase}
                for phase in phases:
                    daily_groups[result['division'],family,phase].append(result)
        evaluated.append((i,item,work,result))
    for group in daily_groups.values():
        if len(group)>1 and any(x.get('small_quantity',{}).get('choice')==APPLY for x in group):
            for result in group:
                if GROUP_HOLD not in result['blockers']:
                    hold(result,GROUP_HOLD)
    mixed=mixed_scaffold_review(evaluated,saved)
    if mixed:
        for row in mixed['rows']:
            index=row['item']-1
            i,item,work,result=evaluated[index]
            choice=item['answers'].get('small_quantity')
            if mixed['incompatible'] and choice==COMPOSITE:
                hold(result,'여러 규격으로 나눈 동일 강관비계는 [주]④ 복합공종 예외를 사용할 수 없습니다. [주]③을 검토하세요.')
            elif mixed['approved'] and choice==MIXED:
                evaluated[index]=(i,item,work,evaluate(con,digest,work,item['answers'],mixed_review=mixed))
    duplicates=inspect(evaluated, saved)
    for group in duplicates:
        for member in group['members']:
            result=evaluated[member['item']-1][3]
            if group['confirmed']:
                reference=member['reference']
                if group['plant']:
                    method='현장 제작 PIPE RACK 별도 계상' if group['field_rack'] else '서로 다른 배관 구간'
                    reference=f"플랜트 배관 [주]①·② · {method} · {reference} · PDF 786쪽"
                elif group.get('scaffold_net'):
                    reference=f"비계주위 보호망 별도 구간 · {reference} · 공통 2-7-1~3 및 2-8-8, PDF 103~104·109쪽"
                result.setdefault('duplicate_references',[]).append(reference)
            else:
                hold(result,group['message'])
    with localcontext() as ctx:
        ctx.prec=64
        for i,item,work,result in evaluated:
            if item.get('direct_quote') is not None:  # TASK-010G: no standard; priced by a reviewed direct quote (material_engine totals)
                from direct_quote import RESULT
                records.append({'item':i,'work_name':item.get('display_name',work),'answers':item.get('answers') or {},'direct_quote':item['direct_quote'],'quantity_result':dict(RESULT)})
                continue
            records.append({'item':i,'work_name':item.get('display_name',work),'answers':item['answers'],'quantity_result':result})
            if result['status']!='resource_quantity_calculated':
                blockers.append(f'품 {i}: 공량 미확정 또는 적용범위 밖')
            for res in result['resources']:
                if res['kind']!='labor':
                    equip.append({'item':i,**res}); continue
                if res['unit']!='인·일':
                    blockers.append(f'품 {i}: 노무 단위 불일치'); continue
                raw=D(res['amount'])
                if not raw.is_finite() or raw<=0:raise ValueError('invalid calculated labor quantity')
                try: applied=raw.quantize(D('0.0001'),rounding=ROUND_HALF_UP)
                except InvalidOperation:raise ValueError('quantity exceeds supported precision') from None
                r=byname.get(norm_role(res['name']))
                row={'item':i,'phase':res['phase'],'role':res['name'],'unit':'인·일','raw_days':format(raw,'f'),'applied_days':format(applied,'f'),'standard_record_id':result['record_id'],'source_cell':res['source_cell'],'wage_code':r['code'] if r else None}
                labor_rows.append(row)
                groups[norm_role(res['name'])]+=applied
                if applied==0: # Do not silently omit tiny quantities under chosen rounding policy.
                    blockers.append(f'품 {i}: {res["name"]} 공량이 4자리 반올림 후 0.0000, 정밀도 검토 필요')
            separate.extend({'item':i,'review':v} for v in result.get('separate_review',[]))
        summary=[];known=0
        for name,days in sorted(groups.items()):
            r=byname.get(name); why=None; mapped=None
            if name in mapping:
                if r:why='원문 직종의 공표 노임이 있어 수동 연결을 쓰지 않습니다(연결 삭제 필요).'
                else:r,mapped,why=role_mapping(mapping[name],byname)
            if why:pass
            elif not r:why='동일 직종 단가 없음(유사직종 자동 대체 금지)'
            elif r['flag']=='unreported':why='해당 기간 미조사 직종'
            elif r['hours_per_day']!=8:why='일일 기준시간 불일치: 검토 필요'
            elif r['flag']=='limited_sample' and r['code'] not in accept:why='조사현장 5개 미만 표시: 적용 확인 필요'
            amount=money(days*D(r['krw_per_day'])) if why is None else None
            if why:missing.append({'role':next(x['role'] for x in labor_rows if norm_role(x['role'])==name),'reason':why})
            else:known+=amount
            summary.append({'role':next(x['role'] for x in labor_rows if norm_role(x['role'])==name),'days':format(days,'f'),'unit':'인·일','wage':r,'amount_krw':amount,'unresolved_reason':why,'role_mapping':mapped})
        complete=(bool(summary) or any('direct_quote' in x for x in records)) and not blockers and not missing
        result={'engine_version':ENGINE,'rounding_policy':POLICY,'scope':'direct_labor_only_test','design_date':design_date,'document_hash':digest,'wage_version_id':vid,
          'wage_source':{k:v for k,v in wages.items() if k!='rates'} if wages else None,
          'wage_version_candidates':choices,'wage_freshness':('known_as_of_only' if iso(design_date)>iso(wages['checked_as_of']) else 'list_checked_as_of_record') if wages else 'unresolved',
          'labor_status':'calculated_test' if complete else 'unresolved','direct_labor_krw':known if complete else None,'known_labor_subtotal_krw':known if any(x['amount_krw'] is not None for x in summary) else None,
          'blockers':blockers,'wage_blockers':wage_blockers,'missing_wages':missing,'labor_rows':labor_rows,'labor_by_role':summary,'items':records,'equipment_quantities':equip,'separate_review':separate,'duplicate_groups':duplicates,'mixed_scaffold_review':mixed,
          'material_cost_krw':None,'direct_expense_krw':None,'direct_construction_total_krw':None,
          'note':'원문 표 텍스트 검토 시험. 직접노무비만 산출. 공구손료·장비경비·재료비는 미구현. 간접공사비 제외. 회사 설계 승인 아님.'}
    if doc_version:
        result['document_version']=f"{doc_version['title']} · {doc_version['version']}"
        result['document_source']={k:doc_version.get(k) for k in ('publisher','title','version','effective_on')}  # TASK-011D: Excel shows the registered record
    return result

def save_run(con,data):
    result=evaluate_labor(con,data)
    with con:
        rid=con.execute('INSERT INTO labor_runs(wage_version_id,document_hash,input_json,result_json,engine_version,created_at) VALUES (?,?,?,?,?,?)',(result['wage_version_id'],result['document_hash'],dumps(data),dumps(result),ENGINE,stamp())).lastrowid
    return rid,result

def load_json(p):return json.loads(p.read_text(encoding='utf-8-sig'))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',type=Path,default=BASE/'labor_test.sqlite')
    sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('init');a.add_argument('pdf',type=Path)
    a=sub.add_parser('calculate');a.add_argument('input',type=Path)
    a=sub.add_parser('import-wages');a.add_argument('file',type=Path);a.add_argument('--confirm-reviewed',action='store_true')
    sub.add_parser('list-wages')
    a=sub.add_parser('show');a.add_argument('run_id',type=int)
    a=p.parse_args()
    with closing(connect(a.db)) as con:
        if a.cmd=='init':
            seed(a.pdf,con,a.db.with_name(a.db.stem+'_search.sqlite')); out={'wage_version_id':seed_wages(con),'scope':'3 role reference test rates, 3 calculation records'}
        elif a.cmd=='import-wages':out={'wage_version_id':register_wages(con,load_json(a.file),reviewed=a.confirm_reviewed)}
        elif a.cmd=='list-wages':out=[{'version_id':r['version_id'],**read_version(r)} for r in con.execute('SELECT * FROM wage_versions ORDER BY effective_date DESC')]
        elif a.cmd=='calculate':
            rid,result=save_run(con,load_json(a.input));out={'run_id':rid,**result}
        else:
            r=con.execute('SELECT * FROM labor_runs WHERE run_id=?',(a.run_id,)).fetchone()
            if r is None:raise SystemExit('run not found')
            out={'run_id':r['run_id'],'input':json.loads(r['input_json']),'result':json.loads(r['result_json'])}
        print(json.dumps(out,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
