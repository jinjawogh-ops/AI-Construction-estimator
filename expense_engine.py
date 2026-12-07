"""v0.4 direct expense proof. Uses the v0.3 pinned wage/quantity calculations.
No artificial commercial rates, indirect costs, VAT, or final contract amount.
"""
from __future__ import annotations
import argparse, json, re, sqlite3, unicodedata
from contextlib import closing
from decimal import Decimal as D, localcontext, InvalidOperation, ROUND_FLOOR
from pathlib import Path
from labor_engine import (connect as labor_connect, evaluate_labor, seed_wages,
    norm_role, iso, nonempty, money, load_json, seed, BASE, PDF_HASH, stamp, dumps, read_version)
from machine_cost import machine_basis

ENGINE = '0.4.0-test'
POLICY = 'item-tool-base-untruncated-from-rounded-days;expense-line-truncate-won-v1'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS expense_runs (
 run_id INTEGER PRIMARY KEY, wage_version_id TEXT REFERENCES wage_versions(version_id),
 document_hash TEXT NOT NULL REFERENCES documents(sha256), input_json TEXT NOT NULL,
 result_json TEXT NOT NULL, engine_version TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS expense_run_immutable_update BEFORE UPDATE ON expense_runs
BEGIN SELECT RAISE(ABORT,'expense snapshot immutable'); END;
CREATE TRIGGER IF NOT EXISTS expense_run_immutable_delete BEFORE DELETE ON expense_runs
BEGIN SELECT RAISE(ABORT,'expense snapshot immutable'); END;
'''

def connect(path):
    con = labor_connect(path); con.executescript(SCHEMA); return con

def decimal(v, *, allow_zero=False):
    if isinstance(v,bool) or v is None: raise ValueError('numeric value required')
    try: x=D(str(v))
    except (InvalidOperation,ValueError,TypeError): raise ValueError('invalid numeric value') from None
    if not x.is_finite() or x<0 or (x==0 and not allow_zero): raise ValueError('positive finite value required')
    return x

def text(v,k): return nonempty(v,k)
def exact(x): return format(x,'f')

def evidence(row, day):
    if row.get('confirmed') is not True: raise ValueError('price review confirmation required')
    if row.get('no_overlap') is not True: raise ValueError('duplicate/included cost review required')
    src=text(row.get('source'),'source'); dt=text(row.get('source_date'),'source_date')
    if iso(dt)>iso(day): raise ValueError('price source date after design date')
    terms=text(row.get('inclusions'),'inclusions')
    return {'source':src,'source_date':dt,'inclusions':terms,'confirmed':True,'no_overlap':True}

def manual_input_issues(line):
    if not isinstance(line, dict):
        return []
    fields = {
        'equipment_rental': (('quantity','장비 대수'),('usage','사용량'),('krw_per_usage','임대 단가')),
        'unit_price': (('quantity','물량'),('krw_per_unit','적용 단가')),
        'fixed_quote': (('amount_krw','견적 금액'),),
        'rental': (('quantity','물량'),('days','사용 일수'),('base_krw_per_unit','기본료'),('daily_krw_per_unit','일일 사용료')),
    }
    kind = line.get('kind')
    if not isinstance(kind, str) or kind not in fields:
        return []
    issues = []
    for key,label in fields[kind]:
        value = line.get(key)
        if value in ('', None):
            issues.append((key, label + '을 입력하세요.'))
            continue
        try:
            decimal(value, allow_zero=key in ('base_krw_per_unit','daily_krw_per_unit'))
        except ValueError as ex:
            minimum = '0 이상의' if key in ('base_krw_per_unit','daily_krw_per_unit') else '0보다 큰'
            message = f'{minimum} 유한한 수치를 입력하세요.' if 'positive finite' in str(ex) else '숫자로 입력하세요.'
            issues.append((key, label + '에 ' + message))
    required = [('name','경비 명칭'),('source','견적서 또는 단가 자료 출처'),
                ('source_date','자료 기준일'),('inclusions','견적에 포함된 작업과 비용')]
    if kind == 'equipment_rental':
        required.append(('equipment_spec','장비 종류와 규격 (예: 소형 공기압축기 2.8㎥/min)'))
        if line.get('usage_unit') not in ('시간','일','월'):
            issues.append(('usage_unit','사용 단위를 시간·일·월 중에서 선택하세요.'))
        if line.get('cost_basis') != 'direct_rental':
            issues.append(('cost_basis','검토한 직접 임대 견적을 단가 기준으로 선택하세요.'))
        for key,label in (('operator','운전원'),('fuel','연료'),('transport','운반')):
            flag = line.get('includes_'+key)
            if type(flag) is not bool:
                issues.append(('includes_'+key,f'{label} 비용이 견적에 포함되었는지 선택하세요.'))
            elif not flag:
                required.append((key+'_review',f'{label} 비용의 별도 처리 근거'))
    for key,label in required:
        if not isinstance(line.get(key),str) or not line[key].strip():
            issues.append((key, f'{label} 항목을 입력하세요.'))
    for key,message in (('confirmed','자료와 적용 단가를 확인하세요.'),('no_overlap','포함 비용과 중복 계상 여부를 확인하세요.')):
        if line.get(key) is not True:
            issues.append((key,message))
    return issues


def manual_line(line, day, wages=None, *, profile=None):
    """Three explicit direct cost types. User-reviewed quote/rate only."""
    if not isinstance(line,dict): raise ValueError('expense line must be object')
    eid=text(line.get('id'),'id'); name=text(line.get('name'),'name')
    if any(t in ''.join(name.split()) for t in ('공구손료','간접노무','일반관리비','이윤','부가가치세','산업안전보건관리비','양중장비')):
        raise ValueError('use standard tool/equipment path; indirect costs out of scope')
    kind=line.get('kind'); ev=evidence(line,day)
    category=line.get('category')
    if category not in ('rental','disposal','transport','testing','other_direct'):
        raise ValueError('unsupported direct expense category')
    with localcontext() as ctx:
        ctx.prec=64
        if kind=='rental':
            if category!='rental': raise ValueError('rental formula needs rental category')
            q=decimal(line.get('quantity')); days=decimal(line.get('days'))
            basic=decimal(line.get('base_krw_per_unit'),allow_zero=True)
            daily=decimal(line.get('daily_krw_per_unit'),allow_zero=True)
            unit=text(line.get('quantity_unit'),'quantity_unit')
            if basic+daily==0: raise ValueError('zero rent requires separate review, not missing value')
            raw=q*(basic+daily*days)
            formula={'quantity':exact(q),'quantity_unit':unit,'days':exact(days),'base_krw_per_unit':exact(basic),'daily_krw_per_unit':exact(daily),'formula':'q * (base + daily * days)'}
        elif kind=='unit_price':
            q=decimal(line.get('quantity')); rate=decimal(line.get('krw_per_unit')); unit=text(line.get('quantity_unit'),'quantity_unit')
            raw=q*rate; formula={'quantity':exact(q),'quantity_unit':unit,'krw_per_unit':exact(rate),'formula':'q * rate'}
        elif kind=='fixed_quote':
            raw=decimal(line.get('amount_krw')); formula={'amount_krw':exact(raw),'formula':'reviewed fixed quote'}
        elif kind=='equipment_rental':  # TASK-010D: a reviewed direct rental quote; no official ownership-cost (손료) table is registered
            if category!='rental': raise ValueError('equipment rental needs rental category')
            if line.get('cost_basis')!='direct_rental': raise ValueError('장비 임대는 검토한 직접 임대 견적만 받습니다. 공식 손료 자료로 계산하려면 계산 방식 「장비 손료(공식 자료 입력)」를 선택하세요.')
            spec=text(line.get('equipment_spec'),'equipment specification'); usage_unit=line.get('usage_unit')
            if usage_unit not in ('시간','일','월'): raise ValueError('장비 사용 단위(시간·일·월)를 선택하세요.')
            q=decimal(line.get('quantity')); use=decimal(line.get('usage')); rate=decimal(line.get('krw_per_usage'))
            includes,reviews={},{}
            for k,label in (('operator','운전원'),('fuel','연료'),('transport','운반')):
                v=line.get('includes_'+k)
                if type(v) is not bool: raise ValueError(f'임대 견적의 {label} 포함 여부를 확인하세요.')
                includes[k]=v
                if not v: reviews[k]=text(line.get(k+'_review'),f'{label} 별도 처리')
            raw=q*use*rate
            formula={'equipment_spec':spec,'quantity':exact(q),'quantity_unit':'대','usage':exact(use),'usage_unit':usage_unit,
                     'krw_per_usage':exact(rate),'rate_unit':f'원/대·{usage_unit}','includes':includes,'excluded_cost_reviews':reviews,
                     'formula':'machines * usage * rate'}
        elif kind=='machine_ownership':  # TASK-011C P2: 공통 8-1-5⑫·8-1-6 (PDF 223). No built-in coefficients or prices: the user enters the official table values
            if category!='rental': raise ValueError('장비 손료는 rental 분류로 입력하세요.')
            data_kind=line.get('data_kind')
            if data_kind not in ('official','manual','test'): raise ValueError('손료 자료 구분을 선택하세요.')
            spec=text(line.get('equipment_spec'),'equipment specification')
            if line.get('vat_excluded') is not True: raise ValueError('건설기계 가격은 부가가치세를 제외한 값만 받습니다(8-1-6 ④). 확인하세요.')
            unit=line.get('acquisition_unit')  # TASK-011D: the published 건설기계 가격 is in 천원; no default
            if unit not in ('천원','원'): raise ValueError('취득가격의 입력 단위(천원/원)를 선택하세요. 공식 건설기계 가격은 천원 단위입니다(8-1-6 ④).')
            entered=decimal(line.get('acquisition_value')); price=entered*(1000 if unit=='천원' else 1)
            if price!=price.to_integral_value(): raise ValueError('원으로 환산한 취득가격은 정수여야 합니다.')
            exp=line.get('coefficient_exponent')
            if type(exp) is not int or not -9<=exp<=-1: raise ValueError('손료계수의 표기 단위(×10의 거듭제곱 지수, 예: -7)를 자료 그대로 입력하세요.')
            coeff={k:decimal(line.get(k+'_coefficient'),allow_zero=True) for k in ('depreciation','maintenance','management')}
            if sum(coeff.values())==0: raise ValueError('시간당 손료계수 합계가 0입니다. 자료를 확인하세요.')
            if line.get('operator_in_operating_cost') is not True:
                raise ValueError('운전원 임금과 기타 운전 노무비를 운전경비로 분류하고 노무비와 중복이 없는지 확인하세요.')
            raw,basis=machine_basis(line,price,coeff,exp,wages,day,profile)
            formula={**basis,'equipment_spec':spec,'data_kind':data_kind,'quantity_unit':'대','usage_unit':'시간',
                     'acquisition_value':exact(entered),'acquisition_unit':unit,'acquisition_krw':exact(price),'coefficient_exponent':exp,
                     **{k+'_coefficient':exact(v) for k,v in coeff.items()},
                     'source_rule':'공통 8-1-5 ⑫ 시간당 손료 원미만 절사, 8-1-6 기계손료·운전경비·수송비, 8-1-7 보정 (PDF 223~224쪽)',
                     'formula':'machines × reviewed hourly ownership costs + operating costs + transportation'}
        else: raise ValueError('unsupported direct expense formula')
        if money(raw)<=0: raise ValueError('expense rounds to zero; review required')
        return {'id':eid,'name':name,'category':category,'kind':kind,**ev,'basis':formula,'raw_krw':exact(raw),'amount_krw':money(raw)}

def operator_roles(qr):
    """Labor roles of the item that are machine operators (8-1-6 ③ 나: their wages are 운전경비 of the machine)."""
    return sorted({r['name'] for r in qr.get('resources',[]) if r.get('kind')=='labor' and '운전' in str(r.get('name',''))})

_EQUIPMENT_ALIASES = {
    '발전기': ('발전장비', 'generator'),
    '전동드릴': ('전기드릴', '드릴'),
    '고소작업대': ('시저리프트', '시저형'),
    '공기압축기': ('압축기', '컴프레서'),
    '기중기': ('크레인',),
    '불도저': ('불도져', 'bulldozer'),
    '굴착기': ('굴삭기', 'excavator'),
}


def equipment_types(text, names):
    plain = ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())
    return {name for name in names
            if any(alias in plain for alias in (name, *_EQUIPMENT_ALIASES.get(name, ())))}


def light_equipment(qr):
    """Read the explicitly included equipment from the standard's labor-percentage note."""
    words=set()
    for rule in qr.get('pending_cost_rules',[]):
        m=re.search(r'경장비(?:\s*의\s*기계\s*경비)?\s*\(((?:[^()]|\([^()]*\))*)\)',
                    rule.get('evidence') or '') if rule.get('kind')=='labor_cost_percentage' else None
        for part in (m.group(1).split(',') if m else []):
            part=re.sub(r'\s*등$','',re.sub(r'\([^)]*\)','',part).strip())
            if part:
                kind = part.split()[-1]
                words.update(equipment_types(kind, _EQUIPMENT_ALIASES) or {kind})
    return words


def check_light_equipment(line, included, code):
    if not included or not isinstance(line,dict):
        return
    from equipment_profiles import FAMILIES
    name = f"{line.get('name','')} {line.get('equipment_spec','')}"
    families = {v[5] for v in FAMILIES.values()}
    described = equipment_types(name, included | families | _EQUIPMENT_ALIASES.keys() |
                                {'비계','절단기','용접기','융착기','소형천공기'})
    family = FAMILIES.get(code[:4]) if code else None
    identified = {family[5]} if family else described
    if family and described - identified:
        raise ValueError('장비 분류번호의 기종과 입력한 명칭이 다릅니다. 원문 또는 견적서에서 장비 종류를 확인하세요.')
    hit = sorted(included & identified)
    if hit:
        raise ValueError(f"공구손료 비율에 포함된 경장비({', '.join(hit)})는 별도 경비로 다시 계상하지 않습니다(원문 공구손료 주석).")
    if (line.get('category') == 'rental' or line.get('kind') in ('equipment_rental','machine_ownership')
            or line.get('equipment_spec') or '장비' in name) and (len(identified) != 1 or code and not family):
        raise ValueError('공구손료에 포함된 경장비와 구분할 수 없습니다. 공식 분류번호 또는 견적서의 구체적인 장비 종류를 확인하세요.')

GENERAL_TOOL_SOURCE='공통부문 1-2-6 공구 및 경장비 1. 공구손료 (PDF 70쪽): 명시되지 않은 공구손료는 산정근거를 명시하여 인력품(노임할증과 작업시간 증가에 의하지 않은 품 할증 제외)의 3%까지 계상'

def tool_provision(qr):
    """How the item's own standard treats tool cost: a percentage, a separate decision, or nothing written."""
    rules=qr.get('pending_cost_rules',[])
    if any(r.get('kind')=='labor_cost_percentage' for r in rules): return 'rate'
    if any(r.get('kind')=='combined_cost_hold' for r in rules): return 'separate'
    if any(r.get('kind')=='separate_cost_decision' and '공구손료' in (r.get('evidence') or '') for r in rules): return 'separate'
    return None

def general_tool(con,n,qr,rv,labor,wages,block,questions,decisions):
    """TASK-010G: 공통 1-2-6 for a registered rule whose standard says nothing about tool cost. Never automatic:
    applied (0 < rate <= 3%, with its basis) or not applied (with its reason); a missing decision leaves the expense open."""
    g=rv.get('general_tool'); prov=tool_provision(qr)
    if prov:
        if g is not None: block(n,'general_tool','개별 품셈에 공구손료 규정이 있어 공통 1-2-6 일반 공구손료를 따로 계상하지 않습니다(개별 품셈 우선·중복 차단).')
        return None
    if not qr.get('rule_id'): return None  # built-in verified pilots keep their reviewed behaviour (reported to GPT1)
    cap, source, pages = D(3), GENERAL_TOOL_SOURCE, [70]
    if labor['document_hash'] != PDF_HASH:
        from source_registry import tool_policy
        policy = tool_policy(con, labor['document_hash'])
        if policy is None:
            block(n,'general_tool','새 원문의 공통 공구손료 적용 근거를 별도로 검토하세요.');return None
        cap, source, pages = D(policy['rate_cap']), policy['source'], policy['pages']
    if not isinstance(g,dict) or g.get('status') not in ('applied','not_applied'):
        block(n,'general_tool','개별 품셈에 공구손료 규정이 없습니다. 공통부문 1-2-6에 따라 적용(인력품의 3% 이하, 산정근거) 또는 미적용 사유를 정하세요.')
        questions.append({'item':n,'key':'general_tool','label':'공통부문 1-2-6 일반 공구손료 적용 여부','options':['applied','not_applied']}); return None
    if g['status']=='not_applied':
        if g.get('rate_percent') not in (None,'','0',0): block(n,'general_tool','미적용 결정에 적용률이 있습니다.'); return None
        decisions.append({'item':n,'status':'not_applied','reason':text(g.get('reason'),'일반 공구손료 미적용 사유'),'source':source}); return None
    if labor['labor_status']!='calculated_test': block(n,'general_tool','노임단가/공량 확정 후 일반 공구손료를 계산합니다.'); return None
    rate=decimal(g.get('rate_percent'))
    if rate>cap: block(n,'general_tool',f'공통부문 1-2-6 일반 공구손료는 인력품의 {cap}%까지입니다.'); return None
    basis=text(g.get('basis'),'일반 공구손료 산정근거')
    local=[r for r in labor['labor_rows'] if r['item']==n]
    if any('할증' in str(x.get('derivation','')) for x in qr.get('resources',[])) or any(D(g['percent'])!=0 for g in (qr.get('general_conditions') or {}).get('phases',{}).values()):
        block(n,'general_tool','품 할증이 있는 품목은 1-2-6의 할증 제외 인력품 산정을 지원하지 않습니다. 미적용 사유 또는 별도 근거로 처리하세요.'); return None
    base=sum((D(r['applied_days'])*D(wages[norm_role(r['role'])]['wage']['krw_per_day']) for r in local),D(0))
    raw=base*rate/100
    decisions.append({'item':n,'status':'applied','rate_percent':exact(rate),'basis':basis,'source':source})
    return {'item':n,'id':f'auto-general-tool-{n}','name':'공구손료 (공통 1-2-6 일반공구)','kind':'general_tool_percentage','category':'tool',
            'basis':{'labor_base_krw':exact(base),'rate':exact(rate/100),'formula':'item labor base * reviewed general tool rate (<= 3%)','basis':basis},
            'raw_krw':exact(raw),'amount_krw':money(raw),'standard_record_id':qr['record_id'],'source_pdf_pages':pages,'source':source}

_MACHINE_CODE = re.compile(r'(?<!\d)\d{4}[-‐‑–—−]\d{4}(?!\d)')


def machine_identity(spec, profile=None):
    plain = unicodedata.normalize('NFKC', spec).casefold()
    codes = {x.translate(str.maketrans('‐‑–—−', '-----')) for x in _MACHINE_CODE.findall(plain)}
    if profile:
        codes.add(profile['code'])
    if len(codes) > 1:
        raise ValueError('한 경비 항목에서 장비 분류번호를 하나로 확인해야 합니다.')
    name = re.sub(r'[\W_]+', '', _MACHINE_CODE.sub('', plain))
    for source, replacement in (('bulldozer', '불도저'), ('불도져', '불도저'),
                                ('crawler', '무한궤도'), ('크롤러', '무한궤도'),
                                ('wheel', '타이어'), ('ton', 't'), ('톤', 't')):
        name = name.replace(source, replacement)
    return next(iter(codes), None), name


def machine_pair(line, other):
    return sorted(({'id': r['id'], 'kind': r['kind'], 'spec': r['equipment_spec'],
                    'profile': (r.get('equipment_profile') or {}).get('key')}
                   for r in (line, other)), key=lambda r: r['id'])


def check_machine_overlap(row, line, identity, machines, reviews=()):
    code, name = identity
    accepted = []
    for prior_kind, (prior_code, prior_name), prior_line in machines:
        if row['kind'] == prior_kind == 'equipment_rental':
            continue  # multiple rental lines can cover different periods
        if (code and code == prior_code) or (name and name == prior_name and not (code and prior_code)):
            raise ValueError('같은 장비의 임대료와 공식 손료 또는 손료를 중복 계상할 수 없습니다: '+row['basis']['equipment_spec'])
        if code and prior_code and code != prior_code and name != prior_name:
            continue
        pair = machine_pair(line, prior_line)
        matches = [v for v in reviews if isinstance(v,dict) and v.get('members') == pair
                   and v.get('confirmed') is True and isinstance(v.get('reason'),str) and v['reason'].strip()]
        if len(matches) != 1:
            raise ValueError(f"장비 두 항목을 각각 확인하세요: {pair[0]['spec']} / {pair[1]['spec']}. "
                             '이전 초안의 줄별 확인은 해당 장비 쌍의 확인으로 다시 입력하세요.')
        accepted.append(matches[0])
    return accepted


def evaluate_expenses(con,data):
    labor=evaluate_labor(con,data)
    review=data.get('expense_review',{})
    if not isinstance(review,dict): raise ValueError('expense_review must be object keyed by item number')
    expected={str(i['item']) for i in labor['items']}
    if not set(review).issubset(expected): raise ValueError('expense_review references nonexistent item')
    rows=[]; unresolved=[]; questions=[]; seen=set(); day=labor['design_date']; tool_decisions=[]
    wages={norm_role(x['role']):x for x in labor['labor_by_role']}
    def block(i,kind,reason,**extra):
        unresolved.append({'item':i,'kind':kind,'reason':reason,**extra})
    with localcontext() as ctx:
        ctx.prec=64
        for item in labor['items']:
            n=item['item']; qr=item['quantity_result']; rv=review.get(str(n),{})
            if not isinstance(rv,dict): raise ValueError('expense_review entry must be object')
            if qr['status']=='direct_quote': continue  # its direct expense is a component of the reviewed quote
            if qr['status']!='resource_quantity_calculated':
                block(n,'quantity','품셈/공량 미확정'); continue
            # Use rule extracted from the reviewed source, not a global tool rate.
            costs=rv.get('standard_costs',{})
            if not isinstance(costs,dict): raise ValueError('standard_costs must be object')
            decisions={r['id'] for r in qr['pending_cost_rules'] if r.get('registered') and r.get('kind')=='separate_cost_decision'}
            for extra in sorted(set(costs)-decisions): block(n,'standard_cost','이 품에 없는 원문 별도계상 항목',rule_id=extra)
            percent_no=0
            for rule in qr['pending_cost_rules']:
                if rule.get('registered') and rule.get('kind')=='separate_cost_decision':
                    c=costs.get(rule['id'])
                    if not isinstance(c,dict) or c.get('status') not in ('quoted','no_charge'):
                        block(n,'standard_cost','원문 별도계상 항목의 결정 필요: '+rule['evidence'],rule_id=rule['id'])
                        questions.append({'item':n,'key':'standard_costs','rule_id':rule['id'],'label':rule['evidence'],'options':['quoted','no_charge','unknown']}); continue
                    try:
                        ev=evidence(c,day)
                        if c['status']=='quoted':
                            amount=decimal(c.get('amount_krw'))
                            if money(amount)<=0: raise ValueError('expense rounds to zero; review required')
                            kind,reason='fixed_quote',None
                        else:
                            reason=text(c.get('reason'),'no-charge reason')
                            if c.get('amount_krw') not in (None,0,'0'): raise ValueError('no-charge decision conflicts with supplied amount')
                            kind,amount='standard_no_charge',D(0)
                        rows.append({'item':n,'id':f"auto-decision-{n}-{rule['id']}",'name':'원문 별도계상: '+rule['evidence'][:40],'kind':kind,'category':'standard_separate','basis':{'amount_krw':exact(amount),'formula':'reviewed decision on a separately counted source item'},'raw_krw':exact(amount),'amount_krw':money(amount),'no_charge_reason':reason,'standard_record_id':qr['record_id'],'source_pdf_pages':qr['source_pdf_pages'],**ev})
                    except ValueError as ex: block(n,'standard_cost',str(ex),rule_id=rule['id'])
                    continue
                if rule.get('kind')=='material_labor_percentage': continue  # 잡재료비: a direct material cost (material_engine)
                if rule.get('kind')=='combined_cost_hold':
                    block(n,'standard_cost','공구손료와 잡재료비 합산율의 비목별 근거가 없어 공사비를 보류합니다. ' + rule['evidence'])
                    continue
                if rule.get('kind')!='labor_cost_percentage' or not (rule.get('registered') or qr['code'] in ('2-7-2','2-7-3')):
                    block(n,'rule','지원하지 않는 경비 산식',rule=rule); continue
                if labor['labor_status']!='calculated_test':
                    block(n,'tool','노임단가/공량 확인 필요'); continue
                phases=rule.get('phases')
                local_rows=[r for r in labor['labor_rows'] if r['item']==n and (not phases or r['phase'] in phases)]
                base=sum((D(r['applied_days'])*D(wages[norm_role(r['role'])]['wage']['krw_per_day']) for r in local_rows),D(0))
                rate=decimal(rule['rate']); raw=base*rate; percent_no+=1
                basis={'labor_base_krw':exact(base),'rate':exact(rate),'formula':'item labor base * reviewed rate'}
                if phases: basis['phases']=phases
                rows.append({'item':n,'id':f'auto-tool-{n}' if percent_no==1 else f'auto-tool-{n}-{percent_no}','name':'공구손료 및 경장비 기계경비','kind':'standard_labor_percentage','category':'tool','basis':basis,'raw_krw':exact(raw),'amount_krw':money(raw),'standard_record_id':qr['record_id'],'source_pdf_pages':qr['source_pdf_pages'],'source':rule['evidence']})
            try:
                row=general_tool(con,n,qr,rv,labor,wages,block,questions,tool_decisions)
                if row: rows.append(row)
            except ValueError as ex: block(n,'general_tool',str(ex))
            eq=[r for r in labor['equipment_quantities'] if r['item']==n]
            if eq:
                spec=item['answers'].get('equipment_spec')
                if not isinstance(spec,str) or not spec.strip() or spec.strip() in ('미확정','확인 필요'):
                    block(n,'equipment','양중장비 규격 미확정'); questions.append({'item':n,'key':'equipment_spec','label':'현장조건과 안전율에 맞게 선정한 양중장비 규격은?'} )
                else:
                    price=rv.get('equipment')
                    if not isinstance(price,dict) or price.get('status') not in ('quoted','no_charge'):
                        block(n,'equipment','장비 단가/무상제공 근거 미확정'); questions.append({'item':n,'key':'equipment','label':'양중장비 원/대·일 단가와 견적 근거 또는 무상제공 근거를 입력하세요.'})
                    else:
                        try:
                            if price.get('spec')!=spec: raise ValueError('equipment specification mismatch')
                            ev=evidence(price,day)
                            if any(r['unit']!='대·일' for r in eq): raise ValueError('equipment quantity unit mismatch')
                            q=sum((decimal(r['amount']) for r in eq),D(0))
                            if price['status']=='quoted':
                                if price.get('unit')!='원/대·일': raise ValueError('equipment price must be KRW per machine-day; no silent conversion')
                                rate=decimal(price.get('krw_per_day')); raw=q*rate
                                if money(raw)<=0: raise ValueError('equipment amount rounds to zero')
                            else:
                                text(price.get('reason'),'no-charge reason')
                                if price.get('krw_per_day') not in (None,0,'0'): raise ValueError('no-charge rate conflicts with supplied price')
                                rate=raw=D(0)
                            rows.append({'item':n,'id':f'auto-equipment-{n}','name':'양중장비','kind':'standard_equipment','category':'equipment','spec':spec,'basis':{'quantity':exact(q),'quantity_unit':'대·일','krw_per_day':exact(rate),'formula':'machine-days * daily price','phase_quantities':[{ 'phase':r['phase'],'amount':r['amount']} for r in eq]},'price_status':price['status'],'no_charge_reason':price.get('reason'),'raw_krw':exact(raw),'amount_krw':money(raw),'standard_record_id':qr['record_id'],**ev})
                        except ValueError as ex: block(n,'equipment',str(ex))
            elif rv.get('equipment') is not None:
                block(n,'equipment','품셈 내 양중장비 투입량 없음: 별도 장비 근거로 검토 필요')
            state=rv.get('other_status','unknown'); manual=rv.get('lines',[])
            if not isinstance(manual,list): raise ValueError('expense lines must be list')
            pair_reviews=rv.get('machine_pair_reviews',{})
            if not isinstance(pair_reviews,dict) or len(pair_reviews)>500:
                raise ValueError('장비별 비교 확인 형식이 다릅니다.')
            if state not in ('none','entered'):
                block(n,'other','별도 직접경비 및 별도 계상 작업 검토 미완료',review_items=qr['separate_review'])
                questions.append({'item':n,'key':'other_status','label':'비계 임대비, 폐기물 처리비 등 별도 경비와 별도 계상 작업을 검토했나요?','options':['none','entered','unknown'],'review_items':qr['separate_review']})
            else:
                reason=rv.get('review_reason')
                explicit_none=state=='none' and rv.get('none_confirmed') is True
                if (reason is not None and not isinstance(reason,str)) or (not explicit_none and not (reason or '').strip()):
                    block(n,'other','별도 비용 검토 사유 필요')
                if (state=='none' and manual) or (state=='entered' and not manual): block(n,'other','별도 경비 입력과 선택 상태 불일치')
            light=light_equipment(qr); machines=[]
            integrated=any(isinstance(x,dict) and x.get('kind')=='machine_ownership' and x.get('operating_mode')=='calculated' for x in manual)
            included_transport=any(isinstance(x,dict) and x.get('kind')=='machine_ownership'
                                   and x.get('operating_mode')=='calculated' and x.get('transport_mode')=='quoted' for x in manual)
            rates={}
            if integrated:
                wr=con.execute('SELECT * FROM wage_versions WHERE version_id=?',(labor['wage_version_id'],)).fetchone()
                if wr and wr['review_status']=='user_reviewed':
                    rates={norm_role(x['name']):x for x in read_version(wr)['rates']}
            for index,line in enumerate(manual):
                try:
                    issues = manual_input_issues(line)
                    if issues:
                        for field,message in issues:
                            block(n,'manual',f'별도 경비 {index+1}번 · {message}',line_index=index,field=field)
                        continue
                    if included_transport and isinstance(line,dict) and line.get('category')=='transport':
                        raise ValueError('장비 통합 수송비와 별도 수송 항목의 중복을 확인하세요.')
                    from equipment_profiles import validate_line
                    profile = validate_line(con,line,day,labor['document_hash']) if isinstance(line,dict) else None
                    code = machine_identity(f"{line.get('equipment_spec','')} {line.get('name','')}", profile)[0] if light and isinstance(line,dict) else None
                    check_light_equipment(line, light, code)
                    row=manual_line(line,day,rates,profile=profile)
                    if isinstance(line,dict) and line.get('equipment_profile'):
                        row['basis']['equipment_profile']=line['equipment_profile']
                    if row['id'] in seen or row['id'].startswith('auto-'): raise ValueError('duplicate or reserved expense ID')
                    if row['kind'] in ('equipment_rental','machine_ownership'):  # TASK-011C: one machine is priced either by a rental quote or by 손료, never both
                        identity = machine_identity(row['basis']['equipment_spec'], profile)
                        if code:
                            identity = (code, identity[1])
                        reviews=check_machine_overlap(row, line, identity, machines, pair_reviews.values())
                        if identity[0]:
                            row['basis']['equipment_code'] = identity[0]
                        if reviews:
                            row['basis']['distinct_machine_reviews'] = reviews
                    if row['kind']=='machine_ownership' and operator_roles(qr):
                        raise ValueError('운전원 임금은 기계경비의 운전경비로 분류합니다. 이 품의 노무비에 운전 직종('+', '.join(operator_roles(qr))+')이 있어 중복 계상을 막습니다.')
                    if row['kind'] in ('equipment_rental','machine_ownership'):
                        machines.append((row['kind'], identity, line))
                    seen.add(row['id']); rows.append({'item':n,**row})
                except ValueError as ex:
                    reason = str(ex)
                    translated = {
                        'price review confirmation required': ('confirmed','자료·단가 확인과 포함 비용·중복 확인을 선택하세요.'),
                        'duplicate/included cost review required': ('no_overlap','포함 비용과 중복 계상 여부를 확인하세요.'),
                        'equipment rental needs rental category': ('category','경비 분류에서 임대를 선택하세요.'),
                        'rental formula needs rental category': ('category','경비 분류에서 임대를 선택하세요.'),
                        'unsupported direct expense category': ('category','품에 해당하는 직접경비 분류를 선택하세요.'),
                        'price source date after design date': ('source_date','설계 기준일에 적용 가능한 견적 자료의 기준일을 입력하세요.'),
                        'expense rounds to zero; review required': ('krw_per_usage' if line.get('kind')=='equipment_rental' else 'name',
                                                                   '산출 금액이 1원 미만입니다. 수량·단위와 단가를 확인하세요.'),
                    }
                    field,message = translated.get(reason, ('name',reason))
                    if '장비 종류' in reason or '장비 분류번호' in reason:
                        field='equipment_spec'
                    if reason.isascii() and reason not in translated:
                        message='경비 입력값과 견적의 수량·단가·근거를 확인하세요.'
                    block(n,'manual',f'별도 경비 {index+1}번 · {message}',line_index=index,field=field,
                          **({'technical':reason} if reason!=message else {}))
    known=sum(r['amount_krw'] for r in rows)
    complete=not unresolved and labor['labor_status']=='calculated_test'
    return {**labor,'engine_version':ENGINE,'labor_engine_version':labor['engine_version'], 'scope':'direct_labor_expense_only_test','expense_rounding_policy':POLICY,'expense_status':'calculated_test' if complete else 'unresolved','expense_rows':rows,'general_tool_decisions':tool_decisions,'expense_blockers':unresolved,'expense_questions':questions,'known_expense_subtotal_krw':known if rows else None,'direct_expense_krw':known if complete else None,'labor_plus_expense_krw':labor['direct_labor_krw']+known if complete else None,'material_cost_krw':None,'direct_construction_total_krw':None,'note':'시험 범위: 검증된 3개 품셈, 3개 직종 및 명시적 직접경비. 별도 경비/공정은 감독 검토 필요. 재료비 미구현. 제비율·간접비·VAT 제외. 공식 설계 승인 아님.'}

def save_run(con,data):
    r=evaluate_expenses(con,data)
    with con:
        rid=con.execute('INSERT INTO expense_runs(wage_version_id,document_hash,input_json,result_json,engine_version,created_at) VALUES (?,?,?,?,?,?)',(r['wage_version_id'],r['document_hash'],dumps(data),dumps(r),ENGINE,stamp())).lastrowid
    return rid,r

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--db',type=Path,default=BASE/'expense_test.sqlite')
    sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('init');a.add_argument('pdf',type=Path)
    a=sub.add_parser('calculate');a.add_argument('input',type=Path)
    a=sub.add_parser('show');a.add_argument('run_id',type=int)
    a=p.parse_args()
    with closing(connect(a.db)) as c:
        if a.cmd=='init':
            seed(a.pdf,c,a.db.with_name(a.db.stem+'_search.sqlite'));out={'wage_version_id':seed_wages(c),'scope':'3 reviewed test standards / 3 wage roles'}
        elif a.cmd=='calculate':
            rid,r=save_run(c,load_json(a.input));out={'run_id':rid,**r}
        else:
            row=c.execute('SELECT * FROM expense_runs WHERE run_id=?',(a.run_id,)).fetchone()
            if row is None: raise SystemExit('run not found')
            out={'run_id':row['run_id'],'input':json.loads(row['input_json']),'result':json.loads(row['result_json'])}
        print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
