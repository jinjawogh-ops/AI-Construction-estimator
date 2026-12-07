"""v0.5 local direct-material and integrated direct-cost proof.
No price discovery, blanket material rates, indirect costs or VAT.
"""
from __future__ import annotations
import argparse, json, sqlite3, unicodedata
from contextlib import closing
from decimal import Decimal as D, localcontext, ROUND_CEILING
from pathlib import Path
from labor_engine import norm_role
from quantity_calc import work_conversion, shift_work_quantity, work_unit
from expense_engine import (connect as expense_connect, evaluate_expenses, decimal, exact,
    text, money, iso, load_json, seed, seed_wages, BASE, PDF_HASH, stamp, dumps)
ENGINE = '0.5.0-test'
POLICY = 'group-net-then-loss-then-purchase-increment;explicit-price-basis;line-truncate-won-test-v1'
# Reviewed subset of 1-3-1 (PDF pp. 76-79, printed pp. 20-23).
# These are general limits, not automatic applied values. Specific rules take precedence.
GENERAL = {
    'steel_plate': ('강판', '0.10', 77),
    'stainless_plate': ('스테인리스강판', '0.10', 77),
    'steel_pipe': ('강관', '0.05', 77),
    'stainless_pipe': ('스테인리스강관', '0.05', 77),
    'pvc_pe_pipe': ('PVC관/PE관', '0.05', 78),
    'ordinary_bolt': ('일반볼트', '0.05', 77),
    'high_strength_bolt': ('고장력볼트', '0.03', 77),
    'paint': ('도료', '0.02', 78),
    'insulation': ('단열재', '0.10', 78),
}
LOCATION_DEPENDENT = {'steel_pipe','stainless_pipe','pvc_pe_pipe'}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS direct_cost_runs (
 run_id INTEGER PRIMARY KEY, wage_version_id TEXT REFERENCES wage_versions(version_id),
 document_hash TEXT NOT NULL REFERENCES documents(sha256), input_json TEXT NOT NULL,
 result_json TEXT NOT NULL, engine_version TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS direct_cost_run_immutable_update BEFORE UPDATE ON direct_cost_runs
BEGIN SELECT RAISE(ABORT,'direct cost snapshot immutable'); END;
CREATE TRIGGER IF NOT EXISTS direct_cost_run_immutable_delete BEFORE DELETE ON direct_cost_runs
BEGIN SELECT RAISE(ABORT,'direct cost snapshot immutable'); END;
'''

def connect(path):
    c=expense_connect(path); c.executescript(SCHEMA); return c

def canonical(s):
    return ' '.join(unicodedata.normalize('NFKC',s).split()).casefold()

def identity(row):
    return tuple(canonical(text(row.get(k),k)) for k in ('name','material','spec','unit'))

def loss_rule(loss, quantity_basis, policy=None):
    if not isinstance(loss,dict) or loss.get('confirmed') is not True: raise ValueError('자재할증 적용 근거를 확인하세요.')
    mode=loss.get('mode'); reason=text(loss.get('reason'),'loss reason')
    if mode not in ('none','included','general','specific'): raise ValueError('loss unresolved')
    if quantity_basis not in ('net','loss_included'): raise ValueError('quantity basis unresolved')
    if mode=='included':
        if quantity_basis!='loss_included' or loss.get('rate') not in (None,0,'0'): raise ValueError('included loss cannot be applied twice')
        return D(0),{'mode':mode,'reason':reason,'source':text(loss.get('source'),'included loss source'),'rate':'0','confirmed':True}
    if quantity_basis!='net': raise ValueError('already-loss-included quantity must use included mode')
    if mode=='none':
        if loss.get('rate') not in (None,0,'0'): raise ValueError('no loss conflicts with positive rate')
        return D(0),{'mode':mode,'reason':reason,'rate':'0','confirmed':True}
    rate=decimal(loss.get('rate'),allow_zero=True)
    if mode=='specific':
        if loss.get('specific_rule_reviewed') is not True: raise ValueError('specific rule requires source review')
        return rate,{'mode':mode,'reason':reason,'source':text(loss.get('source'),'specific loss source'),'rate':exact(rate),'confirmed':True,'validation':'manual reviewed rule, not automatically verified'}
    if loss.get('specific_rule_present') is not False: raise ValueError('개별 품셈에 별도 할증 규정이 없는지 먼저 확인하세요.')
    cat=loss.get('category')
    if cat not in GENERAL: raise ValueError('general loss category outside reviewed subset')
    name,cap,page=GENERAL[cat]; location=loss.get('location')
    if cat in (policy or {}).get('values',{}):
        cap=exact(D(policy['values'][cat][0])/100)
    if cat in LOCATION_DEPENDENT:
        if location not in ('indoor','outdoor'): raise ValueError('indoor/outdoor condition required')
        if location=='indoor': cap='0.10'
    if rate>D(cap): raise ValueError('general loss exceeds reviewed limit')
    return rate,{'mode':mode,'category':cat,'category_name':name,'location':location,'rate':exact(rate),'max_rate':cap,'reason':reason,'confirmed':True,'document_hash':PDF_HASH,'source':'공통부문 1-3-1','source_pdf_pages':sorted({76,page,79}),'specific_rule_present':False}

def purchase_quantity(q, rate, rounding, unit):
    q=decimal(q); rate=decimal(rate,allow_zero=True)
    if not isinstance(rounding,dict) or rounding.get('confirmed') is not True: raise ValueError('purchase increment review required')
    mode=rounding.get('mode')
    if mode not in ('exact','increment'): raise ValueError('purchase rounding unresolved')
    with localcontext() as ctx:
        ctx.prec=64
        need=q*(D(1)+rate)
        if mode=='exact':
            if rounding.get('increment') is not None: raise ValueError('exact mode cannot have purchase increment')
            return need,need,None
        step=decimal(rounding.get('increment'))
        if rounding.get('unit')!=unit: raise ValueError('purchase increment unit mismatch')
        return need,(need/step).to_integral_value(rounding=ROUND_CEILING)*step,step

def price_amount(row, candidate, procured, step, design_date):
    if candidate.get('confirmed') is not True: raise ValueError('selected price requires confirmation')
    if candidate.get('vat_basis')!='excluded': raise ValueError('price must explicitly exclude VAT')
    if candidate.get('no_overlap') is not True: raise ValueError('included costs/duplicate price review required')
    if identity(candidate)!=identity(row): raise ValueError('selected price specification or quantity unit mismatch')
    source=text(candidate.get('source'),'price source'); dt=text(candidate.get('source_date'),'price source date')
    if iso(dt)>iso(design_date): raise ValueError('price source date after design date')
    if candidate.get('valid_until') is not None:
        end=iso(candidate['valid_until'])
        if end<iso(dt) or end<iso(design_date): raise ValueError('selected price expired')
    terms=text(candidate.get('inclusions'),'price inclusions')
    if candidate.get('includes_transport') not in (True,False) or type(candidate.get('includes_transport')) is not bool: raise ValueError('transport inclusion must be reviewed')
    if candidate['includes_transport'] is False and not text(candidate.get('transport_review'),'transport treatment'): raise ValueError('transport review required')
    unit=row['unit']; basis=candidate.get('basis'); pu=candidate.get('price_unit'); mass=None
    with localcontext() as ctx:
        ctx.prec=64
        if basis=='quantity':
            if pu!=f'원/{unit}': raise ValueError('price quantity unit mismatch')
            billed=procured
        elif basis=='pack':
            if step is None or pu!='원/구매단위': raise ValueError('pack price requires explicit purchase increment')
            if decimal(candidate.get('pack_size'))!=step or candidate.get('pack_unit')!=unit: raise ValueError('price pack size or unit mismatch')
            billed=procured/step
        elif basis=='mass':
            if pu not in ('원/kg','원/t'): raise ValueError('mass price unit mismatch')
            if unit=='kg': mass=procured
            elif unit=='t': mass=procured*1000
            else:
                mass=procured*decimal(row.get('unit_mass_kg'))
                text(row.get('unit_mass_source'),'unit mass evidence')
                if row.get('unit_mass_confirmed') is not True: raise ValueError('unit mass must be reviewed')
            billed=mass if pu=='원/kg' else mass/1000
        else: raise ValueError('unsupported price basis')
        rate=decimal(candidate.get('krw_per_unit')); raw=billed*rate
        if money(raw)<=0: raise ValueError('positive cost rounds to zero; review required')
    return {'selected_price_id':candidate['id'],'selected_price':candidate,'price_source':source,'price_source_date':dt,'price_inclusions':terms,'billing_quantity':exact(billed),'price_unit':pu,'krw_per_unit':exact(rate),'mass_kg':exact(mass) if mass is not None else None,'raw_krw':exact(raw),'amount_krw':money(raw)}

def material_line(row, day, valid_items, policy=None):
    if not isinstance(row,dict): raise ValueError('material line must be object')
    mid=text(row.get('id'),'material ID'); identity(row); unit=row['unit']
    if row.get('scope_confirmed') is not True: raise ValueError('자재 규격, 포함 범위 및 중복 자재 확인란을 선택하세요.')
    allocations=row.get('allocations')
    if not isinstance(allocations,list) or not allocations: raise ValueError('material quantity allocations required')
    items=set(); quantities=[]
    for a in allocations:
        if not isinstance(a,dict) or type(a.get('item')) is not int or a['item'] not in valid_items: raise ValueError('material allocation item invalid')
        if a['item'] in items: raise ValueError('duplicate item allocation; aggregate quantity first')
        items.add(a['item'])
        if a.get('unit')!=unit: raise ValueError('allocation unit mismatch')
        quantities.append({**a,'quantity':exact(decimal(a.get('quantity'))),'basis':text(a.get('basis'),'allocation basis')})
    with localcontext() as ctx:
        ctx.prec=64
        q=sum((D(a['quantity']) for a in quantities),D(0))
        rate,rule=loss_rule(row.get('loss'),row.get('quantity_basis'),policy)
        need,procured,step=purchase_quantity(q,rate,row.get('rounding'),unit)
    out={'id':mid,'name':row['name'],'material':row['material'],'spec':row['spec'],'unit':unit,'allocations':quantities,'quantity_basis':row['quantity_basis'],'input_quantity':exact(q),'required_quantity':exact(need),'procurement_quantity':exact(procured),'purchase_increment':exact(step) if step is not None else None,'loss_rule':rule,'rounding':row['rounding'],'source_document_hash':PDF_HASH}
    if row.get('nominal_mm') not in (None,''):
        out['nominal_mm']=exact(decimal(row['nominal_mm']))
    mode=row.get('supply'); candidates=row.get('price_candidates',[])
    if not isinstance(candidates,list): raise ValueError('price candidates must be list')
    if mode in ('provided','reused'):
        if candidates or row.get('selected_price_id') is not None: raise ValueError('지급·재사용 자재에 구매 단가가 남아 있습니다. 공급 방식과 중복 입력을 확인하세요.')
        if mode=='reused' and row.get('reuse_confirmed') is not True:
            raise ValueError('기존 자재 재사용 사실, 추가 구매 및 정비·가공·운반 경비의 별도 검토를 확인하세요.')
        out.update({'supply':mode,'supply_source':text(row.get('supply_source'),'공급 근거'),'supply_reason':text(row.get('supply_reason'),'구매비가 없는 사유'),'chargeable_quantity':'0','amount_krw':0,'status':'calculated_test'})
        if mode=='provided':
            detail=row.get('contract_value')
            if isinstance(detail,dict):
                basis=detail.get('basis')
                out['contract_value']={k:detail.get(k) for k in ('installer','net','vat','tax','taxable_net')}
                for k in ('basis','tax_basis','separate_scope'):
                    value=detail.get(k)
                    out['contract_value'][k]=value.strip()[:500] if isinstance(value,str) else ''
        return out
    if mode!='purchase': raise ValueError('시공업체 구매, 발주처 지급 또는 기존 자재 재사용을 확인하세요.')
    ids=set(); selected=None
    for c in candidates:
        if not isinstance(c,dict): raise ValueError('price candidate must be object')
        cid=text(c.get('id'),'candidate ID')
        if cid in ids: raise ValueError('duplicate candidate ID')
        ids.add(cid)
        if cid==row.get('selected_price_id'): selected=c
    out.update({'supply':'purchase','chargeable_quantity':exact(procured),'price_candidates':candidates,'amount_krw':None,'status':'unresolved'})
    if selected is None:
        out['blocker']='실제 단가 후보 및 적용단가 선택 필요'; return out
    try: out.update(price_amount(row,selected,procured,step,day));out['status']='calculated_test'
    except ValueError as ex: out['blocker']=str(ex)
    out['price_comparison']=compare_prices(row,selected,candidates)
    return out

def compare_prices(row, selected, candidates):
    """TASK-010D: the other stored prices next to the applied one, for review only. Nothing is chosen or applied here;
    a price of another name/material/spec/unit or another price basis is listed as not comparable."""
    out=[]
    for c in candidates:
        if c is selected: continue
        item={'id':c.get('id'),'source':c.get('source'),'source_date':c.get('source_date'),'krw_per_unit':c.get('krw_per_unit'),
              'price_unit':c.get('price_unit'),'inclusions':c.get('inclusions')}
        try: same=identity(c)==identity(row)
        except ValueError: same=False
        if not same: out.append({**item,'comparable':False,'reason':'규격·재질·단위가 달라 비교·적용 대상이 아님'}); continue
        if (c.get('basis'),c.get('price_unit'))!=(selected.get('basis'),selected.get('price_unit')):
            out.append({**item,'comparable':False,'reason':'단가 기준(물량·포장·중량) 또는 단가 단위가 다름'}); continue
        if any(c.get(k)!=selected.get(k) for k in ('includes_transport','vat_basis','pack_size','pack_unit')) or canonical(str(c.get('inclusions') or ''))!=canonical(str(selected.get('inclusions') or '')):
            out.append({**item,'comparable':False,'reason':'가격 포함범위 또는 구매 포장 조건이 달라 같은 기준으로 비교·대체할 수 없음'}); continue
        try:
            new,old=decimal(selected.get('krw_per_unit')),decimal(c.get('krw_per_unit'))
        except ValueError:
            out.append({**item,'comparable':False,'reason':'단가 값 확인 필요'}); continue
        with localcontext() as ctx:
            ctx.prec=64
            out.append({**item,'comparable':True,'applied_minus_this_krw':exact(new-old),
                        'applied_vs_this_percent':exact(((new-old)/old*100).quantize(D('0.1'))),
                        'vat_basis':c.get('vat_basis'),'includes_transport':c.get('includes_transport')})
    return out

MATERIAL_COMPONENTS = {
    '기계설비': {
        '1-1-2':'배관 본체, 이음·지지 부속 및 별도 용접접합 자재',
        '1-5-1':'배관 본체, 이음·지지 부속 및 접착제',
        '1-5-2':'배관 본체, 고무링·캡 및 이음·지지 부속',
        '1-5-3':'배관 본체, 고무링·캡 및 이음·지지 부속',
        '3-1-1':'보온재, 마감재 및 부속', '3-2-1':'밸브 보온재, 마감재 및 부속',
        '4-1-1':'펌프 본체 및 접속 부속', '5-1-1':'밸브·콕 본체 및 연결 부속',
        '5-3-1':'익스팬션조인트 본체, 연결 부속 및 별도 지지대',
        '9-1-2':'가공·설치할 철재 및 별도 부속', '13-1-1':'플랜트 배관 및 이음·지지 부속',
        '13-1-3':'밸브 본체 및 연결 부속', '13-3-1':'플랜트 보온재·마감재 및 부속',
        '13-5-12':'펌프 본체 및 접속 부속',
    },
    '건축': dict.fromkeys(('11-2-4','11-2-5','11-2-6'),'도료 및 별도 부자재'),
}
NO_NEW_BODY = {
    '공통': {'2-7-2','2-7-3','2-7-4'},
    '유지관리': {'4-1-1','4-1-4','4-1-5','4-1-6','4-1-7'},
}
MATERIAL_ROLES = {'body':'설치 본체','fitting':'부속·연결 자재','consumable':'시공 소모 자재','separate':'별도 계상 자재','other':'기타 검토 자재'}
# These published rules measure the same installed length, count, or mass as the body.
BODY_WORK_QUANTITY = {
    '1-1-2','1-5-1','1-5-2','1-5-3','4-1-1','5-1-1','5-3-1','9-1-2','13-1-1','13-1-3','13-5-12',
}


def material_scope(result):
    """Use the approved section and phase; unfamiliar rules always require a scope review."""
    division=(result.get('division') or '').removesuffix('부문')
    code=result.get('code')
    phases={r.get('phase') for r in result.get('resources',[])}
    if result.get('material_quantities'):
        return {'mode':'required','role':'body','label':'원문 산출 자재량의 자재 및 마감·부속'}
    if result.get('document_hash')==PDF_HASH:
        components=MATERIAL_COMPONENTS.get(division,{}).get(code)
        if components and phases & {'install','install_remove'}:
            scope={'mode':'required','role':'consumable' if division=='건축' else 'body','label':components}
            if division=='기계설비' and code in BODY_WORK_QUANTITY:
                install={(r['quantity'],r['quantity_unit']) for r in result['resources'] if r.get('phase')=='install'}
                if len(install)==1:
                    scope['quantity'],scope['unit']=next(iter(install))
            return scope
        if code in NO_NEW_BODY.get(division,()) and (division=='공통' or phases=={'remove'}):
            return {'mode':'optional','label':'가설·보호·소모 자재 및 별도 구매 여부'}
    return {'mode':'review','label':'본체, 부속·소모 자재 및 별도 구매 범위'}


def material_balance(scope, state, allocated, answers):
    for line,part in allocated:
        role=part.get('role')
        if not isinstance(role,str) or role not in MATERIAL_ROLES:
            raise ValueError('배분 자재의 역할을 설치 본체, 부속, 소모, 별도 계상 또는 기타로 확인하세요.')
        if role!='separate' and (line.get('contract_value') or {}).get('installer')=='separate':
            raise ValueError('현재 도급에 배분한 지급자재가 별도 발주 설치로 지정됐습니다. 도급 설치 물량과 별도 발주 범위를 구분하세요.')
        if role=='other' and not str(part.get('basis','')).strip():
            raise ValueError('기타 자재의 용도와 계상 범위를 입력하세요.')
    role=scope.get('role','body')
    matching=[(line,part) for line,part in allocated if part['role']==role]
    if scope['mode']=='review' and state.get('body_need') not in ('required','not_required'):
        raise ValueError('이 품의 실제 작업에 설치 본체가 필요한지 도면·원문과 대조해 확인하세요.')
    if scope['mode']=='review' and state.get('body_need')=='not_required' and matching:
        raise ValueError('본체 불필요로 확인했지만 설치 본체가 배분됐습니다. 작업 범위와 자재의 역할을 대조하세요.')
    if not matching:
        if scope['mode']=='required' or state.get('body_need')=='required':
            raise ValueError(f"{scope['label']}에 해당하는 {MATERIAL_ROLES[role]} 정미량을 배분하세요.")
        return None

    original_unit=scope.get('unit')
    unit=original_unit
    demand=scope.get('quantity')
    basis=state.get('body_basis')
    if not unit or any(work_conversion(line['unit'],unit) is None for line,_ in matching):
        unit=state.get('body_unit')
        demand=state.get('body_quantity')
        if not work_unit(unit) or not isinstance(basis,str) or not basis.strip():
            raise ValueError(f'{MATERIAL_ROLES[role]}의 정미 수량·단위와 도면 또는 원문 산출 근거를 입력하세요.')
    target=decimal(demand)
    supplies=D(0)
    expected_size=answers.get('size_mm') if role=='body' and original_unit else None
    specs={canonical(line['spec']) for line,_ in matching}
    if len(specs)>1 and (not isinstance(basis,str) or not basis.strip()):
        raise ValueError('본체 규격이 여러 가지입니다. 규격별 설치 범위와 수량을 구분한 조서 근거를 입력하세요.')
    for line,part in matching:
        if expected_size and (not line.get('nominal_mm') or D(line['nominal_mm'])!=D(str(expected_size))):
            raise ValueError(f"{line['name']} 본체의 호칭 규격을 품셈 적용 규격 {expected_size} mm와 대조하세요.")
        shift=work_conversion(line['unit'],unit)
        if shift is None:
            raise ValueError(f"{line['name']}의 {line['unit']}와 검토 기준 {unit}은 바로 대조할 수 없습니다. 근거 있는 같은 물리량의 정미 수량을 입력하세요.")
        gross=D(part['quantity'])
        net=gross
        if line['quantity_basis']=='loss_included':
            if part.get('net_quantity') in ('',None):
                raise ValueError(f"{line['name']}의 입력 수량에 할증이 포함돼 있습니다. 할증 전 정미량을 별도로 입력하세요.")
            net=decimal(part['net_quantity'])
            if net>gross:
                raise ValueError(f"{line['name']}의 정미량이 할증 포함 수량보다 큽니다.")
        supplies+=shift_work_quantity(net,shift)
    if supplies!=target:
        direction='부족' if supplies<target else '초과'
        raise ValueError(f'{MATERIAL_ROLES[role]} 정미 공급량 {exact(supplies)} {unit}이 설치·산출 기준 {exact(target)} {unit}보다 {direction}합니다. 구매·지급·재사용 배분과 정미량을 대조하세요.')
    return {'role':role,'quantity':exact(target),'unit':unit,'basis':basis if isinstance(basis,str) else '',
            'nominal_mm':str(expected_size) if expected_size else None,
            'work_quantity':scope.get('quantity'),'work_unit':original_unit}


def evaluate_direct_cost(con,data):
    prior=evaluate_expenses(con,data); valid_items={i['item'] for i in prior['items']}
    review=data.get('material_review',{})
    if not isinstance(review,dict): raise ValueError('material_review must be object')
    states=review.get('items',{}); lines=review.get('lines',[])
    if not isinstance(states,dict) or not isinstance(lines,list): raise ValueError('invalid material review structure')
    if not set(states).issubset({str(i) for i in valid_items}): raise ValueError('material review references nonexistent item')
    rows=[]; blockers=[]; questions=[]; seen_ids=set(); seen_groups=set(); coverage=set()
    def block(reason,**extra): blockers.append({'reason':reason,**extra})
    for line in lines:
        try:
            if not isinstance(line,dict): raise ValueError('material line must be object')
            mid=text(line.get('id'),'material ID'); group=identity(line)
            if mid in seen_ids: raise ValueError('duplicate material ID')
            supply=line.get('supply')
            unit=work_unit(group[-1])
            detail=line.get('contract_value')
            separate=supply=='provided' and isinstance(detail,dict) and detail.get('installer')=='separate'
            group_key=(*group[:-1],'kg' if unit=='t' else unit,supply if isinstance(supply,str) else '',separate)
            # Share like purchases before rounding. Physically separate supplies retain separate quantities.
            if group_key in seen_groups: raise ValueError('같은 규격과 공급 방식의 자재를 한 줄로 합쳐 배분하세요.')
            seen_ids.add(mid);seen_groups.add(group_key)
            policy=None
            if prior['document_hash']!=PDF_HASH and (line.get('loss') or {}).get('mode')=='general':
                from source_registry import common_policy  # TASK-011C P3: an approved per-version 1-3-1 policy, never the 2026 caps by default
                policy=common_policy(con,prior['document_hash'],'material')
                if policy is None: raise ValueError('이 원문 버전의 공통 재료할증(1-3-1) 정책이 승인되지 않아 계산을 차단합니다. 원문 관리에서 정책을 대조·승인하세요.')
            result=material_line(line,prior['design_date'],valid_items,policy)
            if policy:
                try: pages=sorted(int(policy['page_map'][str(p)]) for p in result['loss_rule']['source_pdf_pages'])
                except KeyError: raise ValueError('재료할증 근거 쪽이 승인 정책의 쪽 대응에 없습니다.') from None
                result['loss_rule']={**result['loss_rule'],'document_hash':prior['document_hash'],'source_pdf_pages':pages,'policy_basis':PDF_HASH,'policy':policy['basis']}
            result['source_document_hash']=prior['document_hash']
            rows.append(result);coverage.update(a['item'] for a in result['allocations'])
            if result['status']!='calculated_test':
                block(result['blocker'],material_id=mid);questions.append({'material_id':mid,'key':'selected_price_id','label':'실제 규격·단위·출처를 확인한 적용단가를 선택해주세요.'})
        except ValueError as ex: block(str(ex),material_id=line.get('id') if isinstance(line,dict) else None)
    quoted={x['item'] for x in prior['items'] if 'direct_quote' in x}
    by_item={it['item']:it for it in prior['items']}
    allocated={item:[] for item in valid_items}
    for line in rows:
        for allocation in line['allocations']:
            allocated[allocation['item']].append((line,allocation))
    for item in sorted(quoted & coverage):
        block('직접견적 품목에는 별도 자재를 배분하지 않습니다(견적 재료비와 중복).',item=item)
    for item in sorted(valid_items - quoted):
        st=states.get(str(item),{})
        if not isinstance(st,dict): raise ValueError('material review item must be object')
        status=st.get('status','unknown')
        reason=st.get('reason')
        explicit_none=status=='none' and st.get('none_confirmed') is True
        choice=st.get('supply_review')
        line_supplies={line['supply'] for line,_ in allocated[item]}
        it=by_item[item]
        scope=material_scope(it['quantity_result'])
        if status=='none' and scope['mode']=='required':
            block(f"{scope['label']}의 공급 방식이 확인되지 않았습니다. 구매·지급·재사용 중 실제 공급 방식을 선택하고 자재 명세를 배분하세요.",item=item)
            continue
        if scope['mode']!='optional' and status in ('none','entered') and (
            st.get('scope_confirmed') is not True
            or status=='none' and (not explicit_none or choice!='none')
            or status=='entered' and (choice not in ('purchase','provided','reused','mixed')
                                       or not isinstance(reason,str) or not reason.strip())
        ):
            block(f"{scope['label']}를 원문과 대조하고 별도 구매 여부와 필요한 자재의 공급 범위를 확인하세요.",item=item)
            continue
        if (choice=='unknown' or choice=='none' and status!='none'
            or len(line_supplies)>1 and (choice!='mixed' or st.get('mix_confirmed') is not True)
            or choice=='mixed' and len(line_supplies)<2 or choice in ('purchase','provided','reused') and line_supplies!={choice}):
            block('품의 공급 방식과 자재 배분을 대조하고 구매·지급·재사용 물량이 중복되지 않았는지 확인하세요.',item=item)
            continue
        if (status not in ('none','entered') or (reason is not None and not isinstance(reason,str))
            or (not explicit_none and not (reason or '').strip())):
            block('자재 필요 여부 미확정',item=item);questions.append({'item':item,'key':'material_review','label':'구매/지급 자재가 필요한가요?','options':['none','entered','unknown']})
        elif (status=='entered')!=(item in coverage): block('자재 검토 상태와 자재내역 불일치',item=item)
        elif status=='entered' and (scope['mode']!='optional' or any(a.get('role') for _,a in allocated[item])):
            try:
                it['material_balance']=material_balance(scope,st,allocated[item],it['answers'])
            except ValueError as ex:
                block(str(ex),item=item,field='body_quantity')
    misc=[]  # TASK-010G: 잡재료비 written as a percentage of the item's labor (e.g. 9-1-2 [주]⑦), kept apart from tool cost
    wages={norm_role(x['role']):x for x in prior['labor_by_role']}
    for it in prior['items']:
        qr=it['quantity_result']
        for rule in (x for x in qr.get('pending_cost_rules',[]) if x.get('kind')=='material_labor_percentage'):
            n=it['item']
            try:
                if prior['labor_status']!='calculated_test': raise ValueError('노임단가·공량이 확정된 뒤 잡재료비를 계산합니다.')
                rate=decimal(rule.get('rate'))
                with localcontext() as ctx:
                    ctx.prec=64
                    base=sum((D(r['applied_days'])*D(wages[norm_role(r['role'])]['wage']['krw_per_day']) for r in prior['labor_rows'] if r['item']==n),D(0))
                    raw=base*rate
                if money(raw)<=0: raise ValueError('잡재료비가 0원 이하로 계산됩니다. 검토가 필요합니다.')
                misc.append({'id':f'auto-misc-material-{n}','item':n,'name':'잡재료비 (용접봉·볼트 등, 원문 인력품 요율)','kind':'misc_material_percentage',
                             'rate':exact(rate),'rate_cell':rule.get('rate_cell'),'labor_base_krw':exact(base),'raw_krw':exact(raw),'amount_krw':money(raw),
                             'source':rule.get('evidence'),'standard_record_id':qr['record_id'],'source_pdf_pages':qr['source_pdf_pages']})
            except ValueError as ex: block(str(ex),item=n)
    import direct_quote
    quotes,qsum,qblock=[],{'material':0,'labor':0,'expense':0},[]
    for x in prior['items']:
        if 'direct_quote' not in x: continue
        try: v=direct_quote.validate(x['direct_quote'],prior['design_date'])
        except ValueError as ex: qblock.append({'reason':str(ex),'item':x['item']}); continue
        quotes.append({**v,'item':x['item'],'work_name':x['work_name']})
        if v['status']=='reference_only': qblock.append({'reason':'구성이 확인되지 않은 일괄 견적은 참고 금액으로만 표시합니다. 재료비·노무비·직접경비로 나눈 뒤 확정하세요.','item':x['item'],'reference_krw':v['reference_krw']})
        else:
            for k in qsum: qsum[k]+=v['components'][k]
    amounts=[r['amount_krw'] for r in rows+misc if r['amount_krw'] is not None]
    known=sum(amounts) if amounts else None
    complete=not blockers and not qblock
    material_total=sum(amounts)+qsum['material'] if complete else None
    labor_total=prior['direct_labor_krw']+qsum['labor'] if prior['direct_labor_krw'] is not None else None
    expense_total=prior['direct_expense_krw']+qsum['expense'] if prior['direct_expense_krw'] is not None else None
    ready=complete and labor_total is not None and expense_total is not None
    result = {**prior,'engine_version':ENGINE,'expense_engine_version':prior['engine_version'],'scope':'direct_construction_cost_test_only','material_policy':POLICY,'material_status':'calculated_test' if complete else 'unresolved','material_rows':rows,'misc_material_rows':misc,'quote_rows':quotes,'quote_blockers':qblock,'standard_labor_krw':prior['direct_labor_krw'],'standard_expense_krw':prior['direct_expense_krw'],'direct_labor_krw':labor_total,'direct_expense_krw':expense_total,'material_blockers':blockers,'material_questions':questions,'known_material_subtotal_krw':known,'material_cost_krw':material_total,'direct_construction_total_krw':labor_total+expense_total+material_total if ready else None,'direct_cost_status':'calculated_test' if ready else 'unresolved','note':'검증 범위 한정 기술 시험. 직접재료비·직접노무비·직접경비만 산정. 간접비·제비율·VAT 제외. 공식 설계 승인 아님.'}
    result['provided_materials']=[r['id'] for r in rows if r['supply']=='provided']
    result['material_scope_policy']='body-allocation-v1'
    if any(st.get('supply_review') for st in states.values() if isinstance(st,dict)) or any(r['supply']=='reused' for r in rows):
        result['material_supply_policy']='explicit-supply-v1'
    if 'final_cost' in data:
        from final_cost import final_cost
        review = final_cost(result, data['final_cost'])
        if review is not None:
            result['final_cost'] = review
    return result


def evaluate_labor_scope(con, data):
    from labor_engine import evaluate_labor
    from direct_quote import validate as validate_quote
    r=evaluate_labor(con,data)
    standard=r['direct_labor_krw']
    quotes, blockers=[],[]
    quote_labor=0
    for item in r['items']:
        if 'direct_quote' not in item:
            continue
        try:
            q=validate_quote(item['direct_quote'],r['design_date'])
            if q['status']!='itemized':
                raise ValueError('견적의 직접노무비가 분리되지 않았습니다. 비목별 승인 견적이 필요합니다.')
            quotes.append({'item':item['item'],**q})
            quote_labor+=q['components']['labor']
        except ValueError as ex:
            blockers.append({'item':item['item'],'reason':str(ex)})
    known=r['known_labor_subtotal_krw']
    r.update(standard_labor_krw=standard, quote_rows=quotes, quote_blockers=blockers,
             labor_status='unresolved' if blockers else r['labor_status'],
             direct_labor_krw=standard+quote_labor if standard is not None and not blockers else None,
             known_labor_subtotal_krw=(known or 0)+quote_labor if known is not None or quotes else None,
             material_rows=[],expense_rows=[],expense_blockers=[],material_blockers=[],
             material_status='out_of_scope',expense_status='out_of_scope')
    return r


def save_run(con,data,*,result=None):
    r=evaluate_direct_cost(con,data) if result is None else result
    with con:
        r['price_review_version']=1
        rid=con.execute('INSERT INTO direct_cost_runs(wage_version_id,document_hash,input_json,result_json,engine_version,created_at) VALUES (?,?,?,?,?,?)',(r['wage_version_id'],r['document_hash'],dumps(data),dumps(r),ENGINE,stamp())).lastrowid
    return rid,r

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',type=Path,default=BASE/'direct_cost_test.sqlite')
    sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('init');a.add_argument('pdf',type=Path)
    a=sub.add_parser('calculate');a.add_argument('input',type=Path)
    a=sub.add_parser('show');a.add_argument('run_id',type=int)
    a=p.parse_args()
    with closing(connect(a.db)) as c:
        if a.cmd=='init':
            seed(a.pdf,c,a.db.with_name(a.db.stem+'_search.sqlite'));out={'wage_version_id':seed_wages(c),'scope':'3 reviewed test standards / 3 wage roles / reviewed material loss subset'}
        elif a.cmd=='calculate':
            rid,r=save_run(c,load_json(a.input));out={'run_id':rid,**r}
        else:
            row=c.execute('SELECT * FROM direct_cost_runs WHERE run_id=?',(a.run_id,)).fetchone()
            if row is None: raise SystemExit('run not found')
            out={'run_id':row['run_id'],'input':json.loads(row['input_json']),'result':json.loads(row['result_json'])}
        print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=='__main__': main()
