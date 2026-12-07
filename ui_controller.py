"""v0.7 UI adapter: restricted local routing, conditional questions and draft persistence.
No live AI, external prices or automatic approval of unsupported standards.
"""
from __future__ import annotations
import copy, json, re, sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
import uuid
from db_engine import (PDF_HASH, SCAFFOLD_SPLIT, ambiguous_scaffold, evaluate, named_scaffold_kind, norm,
                       pilot_work_name, scaffold_scope_hold, stamp, dumps, lookup as record_lookup)
from quantity_calc import compute as compute_dims, TYPES as DIM_TYPES, work_conversion, shift_work_quantity
from material_engine import connect, evaluate_direct_cost, save_run, GENERAL
from excel_export import export_run
from labor_engine import money as labor_money, norm_role, seed_wages, select_wages
from general_conditions import SPECIAL, guided_configs

INSULATION_PART_COLUMNS={'Fitting':'Fitting(개당)','Hanger':'Hanger(개당)',
                         '밸브':'Valve및Flange(개당)','플랜지':'Valve및Flange(개당)'}
from work_intent import FACILITY as MAINTENANCE_STEEL, SCOPE_LABEL, SCOPE_OPTIONS, classify, pipe_insulation_target, requires_scope, scope_issue, valve_intent_pending
from small_quantity import OPTIONS as SMALL_OPTIONS, LABEL as SMALL_LABEL, BASIS as SMALL_BASIS

TRADES = ['토목','건축','기계설비','전기','정보통신','소방','기타']
FACILITY_SCOPE = {
    'maintenance': ('설비 정비용 발판·정비대', '정비용 발판 잡철물 제작 설치'),
    'steel': ('철재 구조물·지지대', '철제 지지대 잡철물 제작 설치'),
    'building': ('건축 부속시설', '건축 부속시설 설치'),
    'other': ('기타 또는 직접 선택', ''),
}
COATINGS = {
    'fire_paint': ('내화도료 도장', (), '내화 인정 공법·요구 시간·도막 두께를 확인하고 적용 품셈이 없으면 직접견적을 검토하세요.'),
    'sprayed': ('철골 내화 피복뿜칠', ((632,'1-4-3'),), '피복 재료, 요구 내화 시간, 시공 두께와 뿜칠 방식을 원문에서 확인하세요.'),
    'heat': ('고온 환경용 내열도장', (), '설계 사용 온도, 내열도료와 바탕처리·도막 두께를 확인하고 근거가 없으면 직접견적을 검토하세요.'),
    'general': ('일반 방청 및 마감도장', ((692,'11-1-3'),(694,'11-2-6'),(694,'11-2-4'),(694,'11-2-5'),(693,'11-2-2'),(758,'9-2-2'),(759,'9-2-3')),
                '철재면 바탕만들기, 녹막이 붓칠 및 유성 붓칠·롤러칠은 승인한 원문에서 공량을 확인할 수 있습니다. 원문의 공구손료·잡재료비 합산율에는 경비와 재료비의 배분 근거가 없어 공사비를 보류합니다. 발주 기준 또는 승인된 산출내역에서 두 비목별 근거와 도료 수량을 확인한 뒤 담당자 검토를 받으세요. 별도 견적을 검토할 때는 두 비용과 기존 공량의 중복을 확인하세요. 배관은 별도 기준입니다.'),
}
MAT = ['고무발포보온재','발포폴리에틸렌보온재','유리면보온재(글라스울)']
FIELDS = {
    'special': ('특수 작업조건은 무엇인가요?','multi',SPECIAL),
    'method': ('시스템비계 설치·해체에 양중장비를 사용하나요?','select',['manual','lifting']),
    'phase': ('설치와 해체 중 어느 작업을 하나요?','select',['install','remove','both']),
    'height_m': ('해당 높이 구간의 비계 설치 높이(m)','number',None),
    'protection_net': ('비계주위 보호망을 시공하나요?','select',[True,False]),
    'same_quantity': ('입력한 기본 면적이 설치와 해체에 모두 동일한가요?','select',[True,False]),
    'install_m2': ('설치 물량(㎡)','number',None),
    'remove_m2': ('해체 물량(㎡)','number',None),
    'equipment_spec': ('현장조건에 맞게 선정한 양중장비 규격','text',None),
    'diameter_mm': ('배관 호칭경(mm/A)','number',None),
    'thickness_mm': ('보온 두께(mm)','number',None),
    'material': ('기존 보온재 종류','select',MAT),
    'reuse': ('기존 보온재의 재사용을 고려하나요?','select',[True,False]),
    'cut_removal': ('기존 보온재를 절단하여 해체하나요?','select',[True,False]),
    'quantity_m': ('해체 물량(m)','number',None),
    'small_quantity': (SMALL_LABEL,'select',SMALL_OPTIONS),
    'small_quantity_basis': (SMALL_BASIS,'text',None),
    'work_scope': (SCOPE_LABEL,'select',SCOPE_OPTIONS),
}
LABELS = {'manual':'인력 중심 (2-7-2)','lifting':'양중장비 사용 (2-7-3)','install':'설치만','remove':'해체만','both':'설치 및 해체','True':'예','False':'아니오'}


def empty_draft():
    return {'design_id':uuid.uuid4().hex,'title':'','design_date':date.today().isoformat(),'trades':[],'items':[],'materials':[]}


def exact(v):
    if isinstance(v,bool) or v is None: return None
    try:
        if len(str(v))>80:return None
        d=Decimal(str(v))
        if not d.is_finite():return None
        if d.is_zero():return '0'
        if len(d.as_tuple().digits)>40 or not -12<=d.adjusted()<=12 or d.copy_abs()>Decimal('1000000000000'):return None
        return format(d,'f')
    except (InvalidOperation,ValueError,TypeError): return None


def positive(v):
    v=exact(v)
    return v if v is not None and Decimal(v)>0 else None


def quantity(item):
    mode=item.get('quantity_mode','direct'); unit=item.get('unit','')
    if mode=='direct':return positive(item.get('quantity')),unit,'감독 입력 수량'
    if mode=='dimensions':  # TASK-007: the rows are the only source; the direct quantity field is ignored
        try:r=compute_dims(item.get('dimension_type'),item.get('dimension_rows'),item.get('dimension_output_unit'))
        except ValueError as ex:return None,(DIM_TYPES.get(item.get('dimension_type')) or ('',))[0],'치수 산출 보류: '+str(ex)
        return positive(r['quantity']),r['unit'],f"치수 산출 {len(r['rows'])}행 합계 · {r['formula']}"
    dims=item.get('dimensions') or {};length=positive(dims.get('length'));count=positive(dims.get('count'))
    width=positive(dims.get('width')) if mode=='rectangle' else None
    if mode not in ('rectangle','length') or not length or not count or (mode=='rectangle' and not width):
        return None,'㎡' if mode=='rectangle' else 'm','치수 미확정'
    with localcontext() as ctx:
        ctx.prec=40
        q=Decimal(length)*Decimal(count)*(Decimal(width) if width else 1)
        return positive(q),'㎡' if mode=='rectangle' else 'm',f'감독 확인 치수: {length}m × '+(f'{width}m × ' if width else '')+f'{count}개; 실제 품셈 물량 측정기준은 별도 확인'


def route(work_name, *, insulation_choice=False, scope_answer=None):
    n=norm(work_name)
    if scaffold_scope_hold(work_name):return 'hold'
    # Conservative single-work baseline. No semantic claim and no nearest-match promotion.
    if '시스템비계' in n:
        # A conjunction outside the explicit installation/removal pair requires decomposition.
        if any(x in n for x in ('설치제외','해체제외','없음','하지않')):return 'hold'
        conflicts=['강관','강관틀','임대','운반','브라켓','밸브','펌프','보온','배관','액추에이터','익스팬션','철골','도장','보수','교체','설치않','미설치','제외']
        return 'scaffold' if not any(x in n for x in conflicts) else 'hold'
    if pipe_insulation_target(work_name,allow_generic=insulation_choice) and classify(work_name,scope_answer)=='remove':
        scope=re.sub(r'재사용(?:하지않|없음)', '', n)
        if '및' in scope or '+' in work_name or any(x in scope for x in ('없음','하지않','해체제외')):return 'hold'
        return 'insulation'
    return 'hold'


def _tokens(name):
    n=norm(name); result={}
    def add(s,weight):
        k=norm(s)
        if k:result[k]=max(weight,result.get(k,0))
    for t in re.split(r'[\s,()/+·:;]+',name):
        if len(norm(t))>=2 and norm(t) not in ('설치','해체','철거','교체','작업','공사','및','취부','취외') and not re.fullmatch(r'\d+[a-zA-Z]*',norm(t)):add(t,4)
    for terms,queries in [
        (['시스템비계'],[('시스템비계',15)]),(['강관틀비계'],[('강관틀비계',15)]),(['비계'],[('비계',5)]),
        (['배관보온','보온재','보온작업'],[('배관보온',12),('보온',5)]),(['보온'],[('보온',6)]),
        (['익스팬션조인트','신축이음'],[('익스팬션조인트',17),('fitting취부',7),('일반기계설비철거및이설',6)]),
        (['밸브','밸브교체','valve'],[('밸브',13),('일반기계설비철거및이설',4)]),
        (['액추에이터','actuator'],[('액추에이터',15),('밸브',7),('일반기계설비철거및이설',6)]),
        (['펌프','pump'],[('펌프',13)]),(['pvc','피브이씨'],[('pvc',12),('합성수지관',8)]),
        (['배관'],[('배관',7)]),(['베셀','vessel','탱크'],[('탱크',8),('기기설치',6),('일반기계설비철거및이설',6)]),
        (['보온','배관','밸브','익스팬션','펌프'],[('일반기계설비철거및이설',3)]),
        (['eht','열선'],[('열선',8)]),
        (['잡철물'],[('잡철물제작및설치',40),('잡철물',16)]),  # supervisors write it as one word: 잡철물제작설치
        (['안전망','보호망'],[('안전망',12),('보호망',10)]),   # the standard titles 2-8-7 as 안전망, practice says 보호망
        (['굴착'],[('굴착',9)])]:                              # 인력굴착 is one word in practice
        if any(norm(t) in n for t in terms):
            for t,w in queries:add(t,w)
    if any(t in n for t in MAINTENANCE_STEEL):
        add('잡철물제작및설치',45)
        if any(t in n for t in ('플랜트','데크','deck','handrail','파이프랙')):
            add('플랜트철구조물',32)
    if any(t in n for t in ('방청','녹막이','유성페인트','바탕만들기')):
        for t in ('녹막이페인트','유성페인트','바탕만들기'):
            add(t,8)
    return result


def candidates(index_path, name, limit=8, document_hash=PDF_HASH, work_target=None):
    from standard_search import search
    rows = search(index_path, name, _tokens(name), route(name) if document_hash==PDF_HASH else None, document_hash, work_target)
    n = norm(name)
    priority=[]
    if document_hash == PDF_HASH and any(t in n for t in ('보온','단열')) and any(t in n for t in ('밸브','valve','플랜지','피팅','fitting','행거','hanger','부속','엘보')) and classify(name)=='remove':
        priority=[(979,'4-1-7'),(813,'13-3-1')]
    elif document_hash == PDF_HASH and pipe_insulation_target(name,allow_generic=True):
        priority=[(978,'4-1-4'),(813,'13-3-1')] if classify(name) in ('remove','both','ambiguous') else [(813,'13-3-1'),(978,'4-1-4')]
    elif document_hash == PDF_HASH and ('밸브' in n or 'valve' in n) and not any(t in n for t in ('보온','도장','감압','알람','안전밸브','액추에이터')):
        field_names = ('플랜트','취부','취외','탈착','교체','매뉴얼','메뉴얼')
        priority = [(790,'13-1-3'),(730,'5-1-1')] if any(t in n for t in field_names) else [(730,'5-1-1'),(790,'13-1-3')]
        if classify(name) in ('remove','both','ambiguous'):
            priority.insert(1,(979,'4-1-7'))
    if priority:
        exact = [row for page, code in priority for row in search(index_path,code,_tokens(code),None,document_hash)
                 if (row['page'],row['code']) == (page,code)]
        rows = list({(row['page'],row['code']):row for row in rows + exact}.values())
        ranks = {key: i for i, key in enumerate(priority)}
        rows.sort(key=lambda row:ranks.get((row['page'],row['code']),len(ranks)))
    return rows[:limit]


def work_guidance(item, document_hash):
    if document_hash != PDF_HASH:
        return None
    name = norm(item.get('work_name',''))
    if '시설' in name and any(t in name for t in ('편의','부속','부대')) and not any(t in name for t in MAINTENANCE_STEEL):
        return {'facility_options': [(key,label) for key,(label,_) in FACILITY_SCOPE.items()],
                'note': '시설 명칭만으로 작업 범위를 확정하기 어렵습니다. 설치하는 대상이나 재질을 확인하세요.'}
    if any(t in name for t in ('내화','내열','방청','녹막이','도장','페인트','바탕만들기')):
        selected = item.get('coating_kind')
        if not isinstance(selected,str) or selected not in COATINGS:
            proposed = 'heat' if '내열도장' in name and not any(t in name for t in ('내화','뿜칠','방청')) else None
            return {'coating_options': [(k,v[0]) for k,v in COATINGS.items()],
                    'proposed': proposed,
                    'note': '도장 목적과 공법을 확인하세요. 내화도료·피복뿜칠·내열도장·일반도장은 적용 범위가 다릅니다.'}
        label, refs, note = COATINGS[selected]
        return {'coating_options': [(k,v[0]) for k,v in COATINGS.items()], 'label':label,'note':note,'references':refs}
    if any(t in name for t in MAINTENANCE_STEEL):
        return {'label':'정비편의시설 구성 확인',
                'note':'잡철물 9-1-2는 철재 제작·설치 후보입니다. 제품·규격철물·현장제작 중 범위와 중량 근거를 확인하세요. 같은 범위의 용접·잡재료·공구손료를 중복 계상하지 말고, 비계와 도장은 계약 범위와 별도 원문을 대조하세요.',
                'references':[(757,'9-1-2')],
                'components':['철골 제작 및 설치','기존 시설 해체','발판 및 그레이팅','비계','바탕처리','방청 및 마감도장','별도 장비 및 자재']}
    return None


def dimension_rows(item,a,warnings,kinds,bands=None):
    """TASK-007 dimension mode. Records the rows in the answers; returns (result, scaffold top height) or (None, None) when held.
    A formula is used only for the standards it fits (kinds); a scaffold's rows must stay inside one height band ([주]②)."""
    try:r=compute_dims(item.get('dimension_type'),item.get('dimension_rows'),item.get('dimension_output_unit'))
    except ValueError as ex:
        warnings.append('치수 산출 보류: '+str(ex));return None,None
    a['quantity_rows']=r
    if r['kind'] not in kinds:
        warnings.append(f"이 품셈에는 '{DIM_TYPES[r['kind']][1]}' 산출을 쓰지 않습니다(품셈마다 물량 기준이 다름). 사용 가능: "+(', '.join(DIM_TYPES[k][1] for k in kinds) or '없음(직접 입력)'))
        a['_ui_routing_hold']=True;return None,None
    if r['kind']!='scaffold':return r,None
    hi=max(Decimal(x['metres']['top']) for x in r['rows'])
    band=[b for b in bands or [] if Decimal(b[0])==0 and hi<=Decimal(b[1])]
    if not band or any(Decimal(x['metres']['bottom'])!=0 for x in r['rows']):
        warnings.append('치수 산출 보류: 바닥부터 한 높이 구간 안의 직사각형 측면만 검토할 수 있습니다. 높이 분할·면적 배분 근거를 확인한 뒤 검토된 물량을 직접 입력하세요.')
        a['_ui_routing_hold']=True;return None,None
    warnings.append('직사각형 측면의 측정 범위와 실제 적용 면적을 검토하세요. 원문은 높이별 시공량을 제시합니다.')
    r['height_band_m']=list(band[0])
    return r,(format(hi.normalize(),'f'),band[0])


def question(key, value=None, inferred=False):
    label,kind,opts=FIELDS[key]
    q={'key':key,'label':label,'kind':kind,'options':opts,'value':value,'inferred':inferred}
    if kind=='number':
        units={'height_m':'m','install_m2':'㎡','remove_m2':'㎡','quantity_m':'m','diameter_mm':'mm','thickness_mm':'mm'}
        q['numeric']={'unit':units[key],'bounds':[['>','0']]+([['<=','30']] if key=='height_m' else [])}
    return q


def invalid_work_quantity(value):
    if value is None or value=='':
        return ''
    try:
        numeric=Decimal(str(value))
    except (InvalidOperation,ValueError):
        return '유효한 숫자를 입력하세요.'
    if not numeric.is_finite():return '유한한 숫자를 입력하세요.'
    if numeric<=0:return '0보다 큰 물량을 입력하세요.'
    if not positive(value):return '지원 범위(10⁻¹² 이상 1조 이하, 유효 숫자 40자리 이내)의 물량을 입력하세요.'
    return ''


def quantity_input_issues(answers, keys):
    conflicts=answers.setdefault('_ui_quantity_conflicts',[])
    for key in keys:
        raw=answers.get(key)
        error=invalid_work_quantity(raw)
        if error and not any(c['field']==key for c in conflicts):
            label={'quantity':'기본 물량','install_m2':'설치 물량','install_qty':'설치 물량','remove_m2':'해체 물량','remove_qty':'해체 물량'}.get(key,'품셈 적용 물량')
            conflicts.append({'field':key,'invalid':True,'entered':str(raw)[:80],'message':f'{label} · {error}'})
    if not conflicts:answers.pop('_ui_quantity_conflicts',None)


def reconcile_quantity(answers, inferred, value, unit, rule_unit, keys):
    """Only link answers that refer to the same physical quantity and work scope."""
    quantity_input_issues(answers,keys)
    shift = work_conversion(unit, rule_unit)
    if not keys or shift is None:
        return None
    converted = positive(shift_work_quantity(value, shift)) if value is not None else None
    conflicts = answers.get('_ui_quantity_conflicts',[])
    if value is not None and converted is None:
        conflicts.append({'field':keys[0], 'message':'환산한 적용 물량이 지원 수치 범위를 벗어납니다.'})
    for key in keys:
        entered = positive(answers.get(key))
        if converted is not None and entered is not None and Decimal(entered) != Decimal(converted):
            conflicts.append({'field':key, 'value':entered,
                              'message':f'기본 물량({value} {unit})과 품셈 물량({entered} {rule_unit})이 다릅니다. 실제 물량을 확인하세요.'})
        elif converted is not None and answers.get(key) in (None,''):
            answers[key] = inferred[key] = converted
    if conflicts:
        answers['_ui_quantity_conflicts'] = conflicts
    return {'keys':keys, 'unit':rule_unit, 'value':converted}


def prepare_registered(con,index_path,item,name,with_candidates,document_hash=PDF_HASH):
    """An item whose answers name a registered rule: questions and calculation come from that rule."""
    from standard_rules import lookup, scope_parts
    given=item.get('answers',{});found=lookup(con,document_hash,given.get('rule_key'))
    payload=found[1] if found else None
    numeric={'rule_qty','install_qty','remove_qty'}|({s['key'] for s in payload['selectors'] if s['kind']!='choice'}|{c['key'] for c in payload['conditions'] if c.get('kind')=='limit'} if payload else set())
    allowed={'rule_key','rule_id','rule_revision','special','equipment_spec','phase','target_confirm','general_conditions','small_quantity','small_quantity_basis','small_quantity_basis_choice','work_scope'}|numeric|({x['key'] for k in ('conditions','selectors','adjustments') for x in payload[k]} if payload else set())
    if payload:
        allowed.update(part['key'] for condition in payload['conditions'] for part in scope_parts(payload,condition))
    if payload and any(x.get('cap') for x in payload['adjustments']):
        allowed.update(('valve_review_basis','valve_review_rate'))
    a={k:copy.deepcopy(v) for k,v in given.items() if k in allowed}
    a['_require_pin']=True
    a['_ui_structured_scope']=True
    kind=item.get('scaffold_kind') or named_scaffold_kind(name)
    if kind and payload and (ambiguous_scaffold(name) or named_scaffold_kind(name)):
        codes=('2-7-2','2-7-3') if kind=='system' else (kind,)
        if payload['code'] not in codes or not payload['division'].startswith('공통'):
            a['_ui_routing_hold']=True
        a['scaffold_kind']=kind
    limits={c['key'] for c in payload['conditions'] if c.get('kind')=='limit'} if payload else set()
    for k in (numeric-{'rule_qty','install_qty','remove_qty'})&set(a):a[k]=exact(a[k]) if k in limits else positive(a[k])
    q,unit,basis=quantity(item);inferred={};warnings=[];linked=None
    def set_auto(k,v):
        if a.get(k) in (None,'') and v is not None:a[k]=v;inferred[k]=v
    dims=item.get('quantity_mode')=='dimensions'
    if dims:
        for k in ('rule_qty','install_qty','remove_qty'):a.pop(k,None)  # no second quantity next to the rows
        bands=[x for x in payload['selectors'] if x['kind']=='band'] if payload else []
        # Material mass/volume alone does not establish the scope of a registered work rule.
        kinds=(('length','area')+(('plate_weight','grating_weight') if payload.get('mass_quantity') else ())
               +(('insulation_volume',) if payload.get('volume_quantity') else ())) if payload else ()  # TASK-010G ton rules, TASK-011C 13-3-1 ⑨
        if bands:
            scaffold_rule=(payload['rule_key'] in ('공통:2-7-1','공통:2-7-2','공통:2-7-3','공통:2-7-4')
                           and len(bands)==1 and bands[0]['key']=='height_m')
            kinds=('scaffold',) if scaffold_rule else ()
        r,top=dimension_rows(item,a,warnings,kinds,
                             [tuple(b) for b in bands[0]['bounds'].values()] if bands else None)
        if r is None:q=None
        elif top:
            if a.get(bands[0]['key']) not in (None,'') and not Decimal(top[1][0])<Decimal(str(a[bands[0]['key']]))<=Decimal(top[1][1]):
                warnings.append('입력한 높이와 비계 치수 행의 높이 구간이 다릅니다.');a['_ui_routing_hold']=True;q=None
            set_auto(bands[0]['key'],top[0])
    if payload:
        phases=payload['phases']
        key='rule_qty' if payload['calculation_type']!='daily_crew' or phases==['install_remove'] else (phases[0] if len(phases)==1 else a.get('phase'))
        if key in ('install','remove'):key+='_qty'
        rule_unit=payload['quantity']['unit']
        if key in numeric:
            linked=reconcile_quantity(a,inferred,q,unit,rule_unit,[key])
            if q and not linked:
                warnings.append(f'기본 물량 {q} {unit} · 품셈에 사용할 {rule_unit} 실측 물량을 별도로 입력하세요.')
        elif payload['calculation_type']=='daily_crew' and a.get('phase')=='both':
            quantity_input_issues(a,[p+'_qty' for p in phases])
        if q and linked and linked['value'] is not None and unit != rule_unit:
            basis=f'입력 {q} {unit} = {linked["value"]} {rule_unit}'
        sizes=re.findall(r'(?<!\d)(\d+)\s*[aA](?![a-zA-Z0-9])',name)
        if len(sizes)==1 and 'size_mm' in numeric:set_auto('size_mm',sizes[0])
    if item.get('quantity_mode','direct')=='direct':
        a['quantity']=item.get('quantity');quantity_input_issues(a,['quantity'])
    a['quantity']=q;a['quantity_unit']=unit;a['quantity_basis_note']=basis
    if document_hash==PDF_HASH and route(name)!='hold':
        a['_ui_routing_hold']=True;warnings.append('작업명이 기존 검증 품셈 경로에도 해당합니다. 규칙 선택을 해제하거나 작업명을 구체화하세요.')
    r=evaluate(con,document_hash,name,a)
    waiting={x['key'] for x in r['questions']+r['cost_questions']}
    rows=[{**x,'value':None if x['key']=='small_quantity_basis' and x['key'] in waiting else a.get(x['key']),
           'inferred':x['key'] in inferred} for x in r['question_schema']]
    phases=(payload['phases'] if len(payload['phases'])==1 or a.get('phase')=='both' else [a['phase']] if a.get('phase') in payload['phases'] else []) if payload else []
    return {'family':'registered','input_answers':a,'inferred':inferred,'quantity':q,'unit':unit,'quantity_basis':basis,'phases':phases,
            'linked_quantity':linked,
            'questions':[x for x in rows if x['key'] in waiting],'answered':[x for x in rows if x['key'] not in waiting],
            'warnings':warnings,'result':r,'candidates':candidates(index_path,name,document_hash=document_hash) if with_candidates else []}


SELECTION_SCOPE_FIELDS = ('work_name','work_target','scaffold_kind','coating_kind','coating_method','facility_scope')
SELECTION_ANSWER_FIELDS = ('rule_key','rule_id','rule_revision','pilot_standard')
SELECTION_REQUIRED = '작업 범위와 품셈 선택 기록을 다시 확인하세요. 현재 작업명으로 로컬 검색 후 품셈을 다시 선택하세요.'


def selection_current(item, document_hash):
    answers = item.get('answers', {})
    if not isinstance(answers, dict):
        raise ValueError('작업 답변 형식 오류')
    choice = [answers.get(k) for k in SELECTION_ANSWER_FIELDS]
    reference = item.get('review_standard')
    saved = item.get('standard_selection')
    if not any(v is not None for v in choice) and reference is None:
        return saved is None
    if answers.get('pilot_standard') == 'scaffold':
        choice.append(answers.get('method'))
    return saved == [document_hash, [item.get(k) for k in SELECTION_SCOPE_FIELDS], choice, reference]


def prepare_item(con,index_path,item,with_candidates=True,document_hash=PDF_HASH,require_selection=False):
    name=item.get('scope_work_name') or item.get('work_name') or ''
    if not isinstance(name,str) or not name.strip():raise ValueError('작업명을 입력하세요.')
    if not isinstance(item.get('answers',{}),dict):raise ValueError('작업 답변 형식 오류')
    if item.get('standard_released') is True or scaffold_scope_hold(name) or require_selection and not selection_current(item, document_hash):
        q, unit, basis = quantity(item)
        held = {'pilot_standard':'hold','_ui_routing_hold':True}
        result = evaluate(con,document_hash,name,held)
        result.update(status='review_required',resources=[],blockers=[SCAFFOLD_SPLIT if scaffold_scope_hold(name) else SELECTION_REQUIRED])
        return {'family':'hold','input_answers':held,'inferred':{},'quantity':q,'unit':unit,'quantity_basis':basis,
                'phases':[],'questions':[],'answered':[],'warnings':[],'result':result,
                'candidates':candidates(index_path,name,document_hash=document_hash) if with_candidates else []}
    if 'general_guided' in item.get('answers', {}):
        answers = item['answers']
        item = {**item, 'answers': {**answers, 'general_conditions': guided_configs(answers['general_guided'])}}
    selected_reference = item.get('review_standard')
    if selected_reference is not None:
        if not isinstance(selected_reference, dict) or selected_reference.get('document_hash') != document_hash:
            raise ValueError('검토 대상으로 선택한 원문 버전이 다릅니다. 후보를 다시 선택하세요.')
        page, code = selected_reference.get('page'), selected_reference.get('code')
        if type(page) is not int or not isinstance(code, str):
            raise ValueError('검토 대상 품셈 번호와 쪽을 확인하세요.')
        with closing(sqlite3.connect(Path(index_path).resolve().as_uri()+'?mode=ro', uri=True)) as index:
            row = index.execute('SELECT title FROM headings WHERE page=? AND code=? AND title=?',
                                (page, code, str(selected_reference.get('title', '')))).fetchone()
        if row is None:
            raise ValueError('등록 원문에서 검토 대상을 확인할 수 없습니다. 후보를 다시 검색하세요.')
        a={'pilot_standard':'hold','review_standard':{'document_hash':document_hash,'page':page,'code':code,'title':row[0]},
           '_ui_routing_hold':True}
        q,unit,basis=quantity(item)
        a.update(quantity=q,quantity_unit=unit,quantity_basis_note=basis)
        return {'family':'hold','input_answers':a,'inferred':{},'quantity':q,'unit':unit,'quantity_basis':basis,
                'phases':[],'questions':[],'answered':[],'warnings':[],
                'result':evaluate(con,document_hash,name,a),
                'candidates':candidates(index_path,name,document_hash=document_hash) if with_candidates else []}
    if document_hash!=PDF_HASH or item.get('answers',{}).get('rule_key') is not None:
        return prepare_registered(con,index_path,item,name,with_candidates,document_hash)
    a={k:copy.deepcopy(v) for k,v in item.get('answers',{}).items() if k in FIELDS or k in ('general_conditions','pilot_standard','small_quantity_basis_choice')}
    for k in ('height_m','diameter_mm','thickness_mm'):
        if k in a:a[k]=positive(a[k])
    q,unit,basis=quantity(item); a['quantity']=q; a['quantity_unit']=unit; a['quantity_basis_note']=basis
    selection=a.get('pilot_standard')
    scaffold_kind=item.get('scaffold_kind')
    if scaffold_kind is not None:a['scaffold_kind']=scaffold_kind
    routed_name=pilot_work_name(name,selection,scaffold_kind)
    family=route(routed_name,insulation_choice=selection=='insulation',scope_answer=a.get('work_scope')); inferred={}; warnings=[]; n=norm(routed_name)
    if family=='scaffold' and scaffold_kind not in (None,'system'):family='hold'
    if selection is not None and (selection not in ('scaffold','insulation') or selection!=family):
        family='hold'
    def set_auto(k,v):
        if a.get(k) in (None,'') and v is not None:a[k]=v;inferred[k]=v
    if item.get('quantity_mode')=='dimensions':
        for k in ('install_m2','remove_m2','quantity_m'):a.pop(k,None)  # no second quantity next to the rows
        bands=None
        if family=='scaffold':
            rows=record_lookup(con,PDF_HASH,'공통','2-7-3' if a.get('method')=='lifting' else '2-7-2')[1]['rows']
            bands=sorted({(x['height_gt'],x['height_le']) for x in rows},key=lambda b:Decimal(b[1]))
        r,top=dimension_rows(item,a,warnings,{'scaffold':('scaffold',),'insulation':('length',)}.get(family,tuple(DIM_TYPES)),bands)  # unsupported work: quantity shown, nothing calculated
        if r is None:q=None
        elif top:
            if a.get('height_m') not in (None,'') and not Decimal(top[1][0])<Decimal(str(a['height_m']))<=Decimal(top[1][1]):
                warnings.append('입력한 비계 높이와 치수 행의 높이 구간이 다릅니다.');a['_ui_routing_hold']=True;q=None
            set_auto('height_m',top[0])
            if a.get('same_quantity') is False and (a.get('phase')=='both' or classify(routed_name)=='both'):
                warnings.append('설치·해체 면적이 다르다고 답했습니다. 검토된 단계별 물량을 직접 입력하세요.')
                a['_ui_routing_hold']=True;q=None
            else:set_auto('same_quantity',True)
        a['quantity']=q
    # Keep the supervisor's free work name unchanged in the cost and Excel snapshot.
    explicit=None;linked=None
    if family=='scaffold':
        explicit=classify(routed_name)
        if explicit=='ambiguous':explicit=None
        if explicit and a.get('phase') not in (None,'',explicit):warnings.append('작업명에 명시된 설치·해체 범위와 답변이 다릅니다. 작업명을 수정하세요.');a['_ui_routing_hold']=True
        set_auto('phase',explicit)
        phase=a.get('phase')
        keys=['install_m2','remove_m2'] if phase=='both' and a.get('same_quantity') is True else [phase+'_m2'] if phase in ('install','remove') else []
        linked=reconcile_quantity(a,inferred,q,unit,'㎡',keys)
        if phase=='both' and not keys:quantity_input_issues(a,['install_m2','remove_m2'])
        if q and work_conversion(unit,'㎡') is None:warnings.append('기본 물량 단위가 비계 ㎡와 다릅니다. 해당 단계 면적을 따로 입력하세요.')
    elif family=='insulation':
        linked=reconcile_quantity(a,inferred,q,unit,'m',['quantity_m'])
        if q and not linked:
            a.setdefault('_ui_quantity_conflicts',[]).append({'field':'quantity','invalid':True,'entered':f'{q} {unit}',
                'message':'4-1-4 해체 물량은 길이(m)입니다. 실제 길이와 단위를 다시 확인하세요.'})
        sizes=re.findall(r'(?<!\d)(\d+)\s*[aA](?![a-zA-Z0-9])',name)
        if len(sizes)==1:set_auto('diameter_mm',sizes[0])
    else:
        a['_ui_routing_hold']=True
        if selection=='hold':
            warnings.append('품셈 적용을 보류했습니다. 원문과 현장조건을 확인한 뒤 적용할 품셈을 선택하세요.')
        elif not (selection is None and ambiguous_scaffold(name)):
            warnings.append('계산 규칙이나 작업범위를 확인해야 합니다. 후보 원문을 검토하고 복합 작업은 각각의 품으로 분리하세요.')
    if item.get('quantity_mode','direct')=='direct' and family in ('scaffold','insulation'):
        a['quantity']=item.get('quantity');quantity_input_issues(a,['quantity']);a['quantity']=q
    r=evaluate(con,PDF_HASH,name,a)
    qkeys=[x['key'] for x in r['questions']+r['cost_questions']]
    keys=[]
    if family=='scaffold':
        keys=['method','phase','height_m','protection_net','special']
        if a.get('phase')=='both':
            if q and work_conversion(unit,'㎡') is not None:
                both_entered=bool(positive(a.get('install_m2')) and positive(a.get('remove_m2')))
                if a.get('same_quantity') is True:keys.append('same_quantity')
                elif a.get('same_quantity') is False:keys+=['same_quantity','install_m2','remove_m2']
                elif both_entered:keys+=['install_m2','remove_m2']
                else:
                    keys.append('same_quantity');qkeys=['same_quantity']+[k for k in qkeys if k not in ('install_m2','remove_m2')]
            else:keys+=['install_m2','remove_m2']
        elif a.get('phase')=='install':keys.append('install_m2')
        elif a.get('phase')=='remove':keys.append('remove_m2')
        if a.get('method')=='lifting':keys.append('equipment_spec')
    elif family=='insulation':keys=['diameter_mm','thickness_mm','material','reuse','cut_removal','quantity_m','special']
    else:keys=[];qkeys=[]
    small_questions={q['key']:q for q in r['questions'] if q['key'] in ('small_quantity','small_quantity_basis')}
    if r.get('small_quantity') or 'small_quantity_basis' in small_questions:
        keys+=['small_quantity','small_quantity_basis']
    elif 'small_quantity' in small_questions:
        keys.append('small_quantity')
    if requires_scope(name) or 'work_scope' in a:
        keys.insert(0,'work_scope')
        if any(q['key']=='work_scope' for q in r['questions']) and 'work_scope' not in qkeys:
            qkeys.insert(0,'work_scope')
    missing=[{**question(k,None if k=='small_quantity_basis' else a.get(k),k in inferred),**small_questions.get(k,{})}
             for k in keys if k in qkeys]
    answered=[question(k,a.get(k),k in inferred) for k in keys if k not in qkeys]
    # A previously selected false 'same' value is meaningful, not a missing answer.
    # Prevent a hidden pending same-quantity question from being treated as complete.
    if 'same_quantity' in qkeys and not (positive(a.get('install_m2')) and positive(a.get('remove_m2'))):
        if r['resources']:
            a['_ui_routing_hold']=True;r=evaluate(con,PDF_HASH,name,a)
    phases={'scaffold':{'both':['install','remove'],'install':['install'],'remove':['remove']}.get(a.get('phase'),[]),'insulation':['remove']}.get(family,[])
    return {'family':family,'input_answers':a,'inferred':inferred,'quantity':q,'unit':unit,'quantity_basis':basis,'phases':phases,'questions':missing,'answered':answered,'warnings':warnings,'scaffold_name_phase':explicit,'result':r,'linked_quantity':linked,'candidates':candidates(index_path,name) if with_candidates else []}


def percent(v):
    v=exact(v)
    if v is None:return None
    with localcontext() as ctx:
        ctx.prec=40;return format(Decimal(v)/100,'f')


def validate_draft(d):
    from duplicate_scope import reviews
    if not isinstance(d,dict):raise ValueError('설계 입력 형식 오류')
    if 'design_id' in d and not re.fullmatch(r'[a-f0-9]{32}',str(d['design_id'])):raise ValueError('공사설계 식별자 형식 오류')
    if 'document_hash' in d and not re.fullmatch(r'[a-f0-9]{64}',str(d['document_hash'])):raise ValueError('원문 버전 형식 오류')
    items=d.get('items');materials=d.get('materials')
    if not isinstance(items,list) or len(items)>100 or not isinstance(materials,list) or len(materials)>200:raise ValueError('설계 항목 수 제한 또는 형식 오류')
    if not isinstance(d.get('title'),str) or len(d['title'])>300:raise ValueError('공사명 형식 오류')
    if not isinstance(d.get('general_reviewer',''),str) or len(d.get('general_reviewer',''))>100:raise ValueError('검토 감독자 이름 형식 오류')
    if not isinstance(d.get('trades'),list) or any(t not in TRADES for t in d['trades']):raise ValueError('공종 형식 오류')
    if d.get('wage_version_id') not in (None,'') and not re.fullmatch(r'[a-f0-9]{64}',str(d['wage_version_id'])):raise ValueError('노임 버전 형식 오류')
    if not isinstance(d.get('wage_override_reason',''),str) or len(d.get('wage_override_reason',''))>300:raise ValueError('노임 버전 선택 사유 형식 오류')
    try:date.fromisoformat(d.get('design_date',''))
    except (ValueError,TypeError):raise ValueError('설계기준일을 입력하세요.') from None
    ids=[]
    work_groups={}
    valve_pairs={}
    for item in items:
        if not isinstance(item,dict) or not isinstance(item.get('id'),str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',item['id']):raise ValueError('품 식별자 형식 오류')
        ids.append(item['id'])
        if not isinstance(item.get('work_name'),str) or len(item['work_name'])>300:raise ValueError('작업명 형식 오류')
        source_name=item.get('scope_work_name',item['work_name'])
        if not isinstance(source_name,str) or len(source_name)>300:raise ValueError('시공범위 작업명 형식 오류')
        insulation_material=item.get('insulation_material','')
        if not isinstance(insulation_material,str) or len(insulation_material)>160:raise ValueError('보온재 사양은 160자 이내로 입력하세요.')
        if 'exclusion_reason' in item and (not isinstance(item['exclusion_reason'],str)
                or not 0<len(item['exclusion_reason'].strip())<=300):
            raise ValueError('산출 제외 사유를 300자 이내로 입력하세요.')
        if not isinstance(item.get('expense',{}),dict) or not isinstance(item.get('material',{}),dict):raise ValueError('검토 상태 형식 오류')
        if not isinstance(item.get('answers',{}),dict):raise ValueError('작업 답변 형식 오류')
        if item.get('valve_group') is not None and item.get('phase_group') is not None:
            raise ValueError('한 산출 행에 작업 그룹을 두 개 지정할 수 없습니다.')
        kind='phase_group' if item.get('phase_group') is not None else 'valve_group'
        group=item.get(kind)
        if group is not None:
            if (not isinstance(group,dict) or set(group)!={'id','title','phase','mode'}
                    or not isinstance(group['id'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',group['id'])
                    or not isinstance(group['title'],str) or not group['title'].strip() or len(group['title'])>300
                    or group['phase'] not in ('install','remove') or group['mode'] not in ('install','remove','replace','reinstall')):
                raise ValueError('작업 단계 그룹 형식 오류')
            if kind=='phase_group' and (classify(source_name,item.get('answers',{}).get('work_scope'))!=group['phase']
                    or not any(term in source_name for term in ('보온','단열'))
                    or item.get('insulation_target','pipe') not in ('pipe','parts')
                    or item.get('insulation_detail') not in (None,'직관',*INSULATION_PART_COLUMNS)):
                raise ValueError('보온 상위 작업의 대상과 산출 단계를 확인하세요.')
            work_groups.setdefault((kind,group['id']),[]).append(group)
        if 'valve_pair_id' in item:
            pair=item['valve_pair_id']
            if (kind!='valve_group' or not group or group['mode']!='reinstall'
                    or not isinstance(pair,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',pair)):
                raise ValueError('밸브 연결 규격 식별자 형식 오류')
            valve_pairs.setdefault((group['id'],pair),[]).append(group['phase'])
    for (kind,_),groups in work_groups.items():
        first=groups[0]
        phases={group['phase'] for group in groups}
        expected={'install','remove'} if first['mode'] in ('replace','reinstall') else {first['mode']}
        if phases!=expected or any((g['mode'],g['title'])!=(first['mode'],first['title']) for g in groups):
            raise ValueError('상위 작업의 산출 단계와 작업명을 확인하세요.')
    if any(sorted(phases)!=['install','remove'] for phases in valve_pairs.values()):
        raise ValueError('연결한 밸브 규격에는 철거와 재취부 단계가 각각 하나씩 필요합니다.')
    if len(set(ids))!=len(ids):raise ValueError('중복 품 식별자')
    if any(not isinstance(x,dict) for x in materials):raise ValueError('자재 내역 형식 오류')
    for k,limit in (('role_mappings',50),('accepted_limited_codes',200)):  # TASK-010G
        v=d.get(k,[])
        if not isinstance(v,list) or len(v)>limit:raise ValueError(f'{k} 형식 오류')
    reviews(d.get('duplicate_reviews', {}))
    return d


def project(con,index_path,d,require_selection=False,scope=None):
    from duplicate_scope import fingerprint
    validate_draft(d)
    if not d['title'].strip() or not d['trades'] or not d['items']:raise ValueError('공사명, 공종 및 작업을 입력하세요.')
    digest=d.get('document_hash',PDF_HASH)
    out={'title':d['title'],'design_date':d['design_date'],'trades':d['trades'],'items':[],'expense_review':{},'material_review':{'items':{},'lines':[]}}
    active=[(i,item) for i,item in enumerate(d['items']) if not item.get('exclusion_reason')]
    excluded=[{'id':item['id'],'name':item['work_name'],'quantity':item.get('quantity'),'unit':item.get('unit'),
               'rule':item['answers'].get('rule_key'),'reason':item['exclusion_reason']}
              for item in d['items'] if item.get('exclusion_reason')]
    if not active:raise ValueError('계산에 포함할 산출 항목을 하나 이상 선택하세요.')
    excluded_ids={item['id'] for item in excluded}
    if excluded:
        out['excluded_items']=excluded
        out['draft_item_indices']=[i for i,_ in active]
    if digest!=PDF_HASH:out['document_hash']=digest
    if d.get('duplicate_reviews'):
        out['duplicate_reviews']=d['duplicate_reviews']
    if d.get('final_cost'):
        out['final_cost'] = copy.deepcopy(d['final_cost'])
    # TASK-005A: several wage versions may share an effective date; the chosen one is kept with the design, never guessed.
    for k in ('wage_version_id','wage_override_reason','role_mappings','accepted_limited_codes'):
        if d.get(k):out[k]=d[k]
    # TASK-006A: an applied price taken from the candidate store must still equal its selection record.
    materials=[]
    if scope!='labor':
        for m in d['materials']:
            allocations=m.get('allocations',[])
            if not isinstance(allocations,list) or any(not isinstance(a,dict) for a in allocations):
                raise ValueError('자재 배분 형식 오류')
            if not allocations or any(a.get('item_id') not in excluded_ids for a in allocations):
                materials.append(m)
    prices = [] if scope=='labor' else [p for m in materials for p in m.get('price_candidates',[]) if isinstance(p,dict) and p.get('id')==m.get('selected_price_id')]+[v.get('expense',{}).get('equipment') for _,v in active]
    for entry in prices:
        if isinstance(entry,dict) and ('selection_id' in entry or
                re.fullmatch(r'[a-f0-9]{16}', str(entry.get('id', ''))) or
                re.search(r'\| 후보 [a-f0-9]{16}\b', str(entry.get('source', '')))):
            from price_candidates import verify_entry
            verify_entry(con,entry,d['design_date'])
    idmap={v['id']:i for i,(_,v) in enumerate(active,1)}
    valve_specs = {}
    for _,item in active:
        if not item.get('valve_group'):
            continue
        a=item['answers']
        kind,pressure=a.get('valve_type'),a.get('pressure')
        size=positive(a.get('size_mm'))
        if isinstance(kind,str) and kind and isinstance(pressure,str) and pressure and size:
            diameter=Decimal(size)
            row='25이하' if kind in ('Screwed Type','Welder-Back Screwed Type') and diameter<=25 else str(diameter.normalize())
            group=item['valve_group']
            valve_specs.setdefault((group['id'],group['phase'],kind,row,pressure),[]).append(item['id'])
    duplicates={item_id for matching in valve_specs.values() if len(matching)>1 for item_id in matching}
    for i,(_,item) in enumerate(active,1):
        name=item.get('scope_work_name') or item['work_name']
        if item.get('standard_mode')=='direct_quote' and not scaffold_scope_hold(name) and not scope_issue(name,item.get('answers',{}).get('work_scope')):
            # TASK-010G: no standard search or rule; the quote is validated by the engine
            out['items'].append({'work_name':name,'answers':{},'direct_quote':copy.deepcopy(item.get('direct_quote') or {})})
        else:
            p=prepare_item(con,index_path,item,False,digest,require_selection=require_selection)
            out['items'].append({'work_name':name,'answers':p['input_answers']})
        inputs=out['items'][-1]
        if name!=item['work_name']:inputs['display_name']=item['work_name']
        if group:=item.get('valve_group'):
            a=inputs['answers']
            prefix='유지관리:4-1-7@기계설비:13-1-3:'
            key=a.get('rule_key') or ''
            qty=positive(item.get('quantity'))
            issue=None
            if valve_intent_pending(item):
                issue='밸브 규격표에서 같은 대상의 재취부인지 신규품 교체인지 확인하세요.'
            elif group['mode']=='reinstall' and 'direct_quote' not in inputs:
                issue='같은 장소 취외·재취부는 13-4-6·4-1-7의 이설 기준과 구분합니다. 이 단계의 승인된 별도 근거와 분리된 직접비를 직접견적에서 검토하세요.'
            elif item['id'] in duplicates:
                issue='같은 작업·단계의 동일 규격 행은 수량을 한 행에 합치세요.'
            elif group['mode']!='reinstall' and 'direct_quote' in inputs:
                issue='밸브 산출 행의 단계에 맞는 승인 품셈을 확인하세요.'
            elif 'direct_quote' not in inputs and (key!='기계설비:13-1-3' if group['phase']=='install' else not isinstance(key,str) or not key.startswith(prefix)):
                issue='이 규격의 단계에 맞는 13-1-3 설치 또는 13-1-3 기반 철거 규칙을 선택하세요.'
            elif not qty or Decimal(qty)!=Decimal(qty).to_integral_value() or item.get('unit')!='개':
                issue='밸브 규격별 수량은 0보다 큰 정수 개수로 입력하세요.'
            if issue:
                inputs.pop('direct_quote',None)
                a['_ui_valve_hold']=issue
        if group:=item.get('phase_group'):
            a=inputs['answers']
            q,unit,_=quantity(item)
            phase=group['phase']
            parts=item.get('insulation_target')=='parts' or a.get('rule_key')=='기계설비:13-3-1:parts'
            part_column=INSULATION_PART_COLUMNS.get(item.get('insulation_detail'))
            issue=None
            if parts and (not q or work_conversion(unit,'개') is None or Decimal(q)!=Decimal(q).to_integral_value()):
                issue='부속품 보온은 실제 부속 개수를 정수로 입력하세요.'
            elif 'direct_quote' in inputs:
                if group['mode']!='reinstall' and not (parts and phase=='remove'):
                    issue='이 보온 산출 행의 단계에 맞는 승인 품셈을 확인하세요.'
            elif group['mode']=='reinstall':
                issue='기존 보온재 재사용의 해체·재설치 적용 근거를 확인할 때까지 보류합니다.'
            elif parts and phase=='remove' and (digest!=PDF_HASH or a.get('rule_key')!='유지관리:4-1-7@기계설비:13-3-1:parts' or part_column and a.get('part')!=part_column):
                issue='부속품 해체는 13-3-1 개당 설치품과 13-4-6·4-1-7 보온재 철거율의 유사 적용 승인 또는 개별 해체품을 검토하세요.'
            elif parts and phase=='remove':
                pass
            elif parts and (digest!=PDF_HASH or a.get('rule_key')!='기계설비:13-3-1:parts' or part_column and a.get('part')!=part_column):
                issue='부속품 설치는 13-3-1 개당 규칙과 대상·구경·두께의 원문 표를 확인하세요.'
            elif parts:
                pass
            elif not q or work_conversion(unit,'m') is None:
                issue='직관 보온의 단계별 물량은 실제 길이(m)로 확인하세요. 개수와 면적은 길이로 대체할 수 없습니다.'
            elif digest!=PDF_HASH or (a.get('pilot_standard')!='insulation' if phase=='remove' else
                    a.get('rule_key') not in ('기계설비:13-3-1:pipe','기계설비:13-3-1:pipe_91')):
                issue='직관 보온의 해체는 유지관리 4-1-4, 설치는 기계설비 13-3-1 관(m당)의 적용 조건과 원문을 확인하세요.'
            if issue:
                inputs.pop('direct_quote',None)
                a['_ui_phase_hold']=issue
        for kind in ('valve_group','phase_group'):
            if group:=item.get(kind):
                inputs['display_name']=group['title'] if group['title']==item['work_name'] else group['title']+' · '+item['work_name']
                if kind=='phase_group' and item.get('insulation_detail'):
                    inputs['display_name']+=' · '+item['insulation_detail']
                if kind=='phase_group' and item.get('insulation_material','').strip():
                    inputs['insulation_material']=item['insulation_material'].strip()
                inputs[kind]=group['id']
                inputs[kind+'_title']=group['title']
                q,unit,_=quantity(item)
                if q and unit:
                    inputs['group_quantity']={'phase':group['phase'],'unit':unit,'quantity':q}
        if 'direct_quote' in inputs and (item.get('valve_group') or item.get('phase_group')):
            q,unit,_=quantity(item)
            quote=inputs['direct_quote']
            if not isinstance(quote,dict) or not q or positive(quote.get('quantity'))!=positive(q) or work_conversion(quote.get('unit'),unit)!=0:
                inputs.pop('direct_quote')
                inputs['answers']['_ui_valve_hold']='별도 직접비 근거의 수량과 단위를 이 산출 행의 입력과 일치시켜 주세요.'
        out['items'][-1]['duplicate_signature']=fingerprint([digest,item])
        if scope=='labor':
            continue
        e=copy.deepcopy(item.get('expense',{}));eq=e.get('equipment')
        # A price is never confirmed automatically. Blank status is unresolved.
        if isinstance(eq,dict) and eq.get('status') not in ('quoted','no_charge'):e.pop('equipment',None)
        elif isinstance(eq,dict) and eq.get('status')=='quoted':eq['unit']='원/대·일'
        out['expense_review'][str(i)]=e
        out['material_review']['items'][str(i)]=copy.deepcopy(item.get('material',{}))
    if scope=='labor':
        out.pop('final_cost',None)
        out['export_scope']='labor'
        return out
    for m in materials:
        row=copy.deepcopy(m);alloc=row.get('allocations',[])
        if not isinstance(alloc,list):raise ValueError('자재 배분 형식 오류')
        alloc=[a for a in alloc if a.get('item_id') not in excluded_ids]
        row['allocations']=[{**a,'item':idmap.get(a.get('item_id')),'unit':row.get('unit')} for a in alloc]
        if not row.get('supply') and alloc:
            choices=[out['material_review']['items'].get(str(a['item']),{}).get('supply_review') for a in row['allocations']]
            if choices[0] in ('purchase','provided','reused') and all(choice==choices[0] for choice in choices):
                row['supply']=choices[0]
        loss=row.setdefault('loss',{}); mode=loss.get('mode')
        row['quantity_basis']='loss_included' if mode=='included' else 'net'
        loss['rate']=percent(loss.get('rate_percent')) if mode in ('general','specific') else '0'
        if mode=='general':loss['specific_rule_present']=False if loss.get('no_specific_rule_confirmed') is True else None
        if mode=='specific':loss['specific_rule_reviewed']=loss.get('confirmed') is True
        rounding=row.setdefault('rounding',{});rounding['unit']=row.get('unit')
        if rounding.get('mode')=='exact':rounding.pop('increment',None)
        for p in row.get('price_candidates',[]):
            # Identity matching is explicitly confirmed by the supervisor; never guess from price text.
            if p.get('basis')=='quantity':p['price_unit']='원/'+str(p.get('unit',''))
            elif p.get('basis')=='pack':p['price_unit']='원/구매단위';p['pack_unit']=p.get('unit')
            if p.get('vat_excluded') is True:p['vat_basis']='excluded'
            if not p.get('valid_until'):p.pop('valid_until',None)
        out['material_review']['lines'].append(row)
    return out


def item_costs(result, inputs):
    """Attribute the existing rounded totals to items in order for display only."""
    numbers = [i['item'] for i in result['items']]
    costs = {n: dict(labor=0, purchase=0, misc=0, quote_material=0, tool=0, other_expense=0) for n in numbers}
    reasons = {n: set() for n in numbers}
    missing = {n: set() for n in numbers}
    source = {norm_role(row['role']): row for row in result['labor_by_role']}
    role_running = {}
    with localcontext() as ctx:
        ctx.prec = 64
        for row in result['labor_rows']:
            name, n = norm_role(row['role']), row['item']
            wage = source[name]
            if wage['amount_krw'] is None:
                reasons[n].add(f"{row['role']} · {wage['unresolved_reason']}")
                missing[n].add('labor')
                continue
            prior = role_running.get(name, Decimal(0))
            current = prior + Decimal(row['applied_days']) * Decimal(wage['wage']['krw_per_day'])
            costs[n]['labor'] += labor_money(current) - labor_money(prior)
            role_running[name] = current
        for row in result['material_rows']:
            if row['amount_krw'] is None:
                continue
            # Share procurement rounding and the final won amount by reviewed input quantity.
            total = Decimal(row['input_quantity'])
            portion, previous = Decimal(0), 0
            for a in sorted(row['allocations'], key=lambda allocation: allocation['item']):
                portion += Decimal(a['quantity'])
                current = row['amount_krw'] if portion==total else int(row['amount_krw'] * portion / total)
                costs[a['item']]['purchase'] += current - previous
                previous = current
    for row in result.get('misc_material_rows', []):
        costs[row['item']]['misc'] += row['amount_krw']
    for row in result['expense_rows']:
        key = 'tool' if row['kind']=='standard_labor_percentage' else 'other_expense'
        costs[row['item']][key] += row['amount_krw']
    for row in result.get('quote_rows', []):
        if row['status']=='reference_only':
            continue
        it = costs[row['item']]
        it['labor'] += row['components']['labor']
        it['quote_material'] += row['components']['material']
        it['other_expense'] += row['components']['expense']
    materials = {row.get('id'): [a['item'] for a in row['allocations'] if a['item'] in costs]
                 for row in inputs['material_review']['lines']}
    for key in ('expense_blockers', 'material_blockers', 'quote_blockers'):
        for blocker in result[key]:
            affected = [blocker['item']] if blocker.get('item') in costs else materials.get(blocker.get('material_id')) or numbers
            for n in affected:
                reasons[n].add(blocker['reason'])
                missing[n].update({'expense_blockers':['expense'], 'material_blockers':['material'], 'quote_blockers':['labor','material','expense']}[key])
    for i in result['items']:
        n, q = i['item'], i['quantity_result']
        if 'direct_quote' not in i and q['status']!='resource_quantity_calculated':
            reasons[n].add('작업 조건 또는 공량 확인 필요')
            missing[n].add('labor')
        if 'direct_quote' not in i:
            reasons[n].update(result['wage_blockers'])
            if result['wage_blockers']:
                missing[n].add('labor')
        for failure in result['blockers']:
            if failure.startswith(f'품 {n}:'):
                reasons[n].add(failure)
                missing[n].add('labor')
    return [{'item':n, **costs[n], 'known':sum(costs[n].values()), 'reasons':sorted(reasons[n]), 'missing':sorted(missing[n])} for n in numbers]


def summarize(r, inputs):
    # Keep nulls, and expose actual reasons rather than replacing with zero.
    result = {k:r.get(k) for k in ('direct_labor_krw','direct_expense_krw','material_cost_krw','direct_construction_total_krw','direct_cost_status','labor_status','expense_status','material_status','labor_by_role','labor_rows','items','expense_rows','general_tool_decisions','material_rows','misc_material_rows','quote_rows','quote_blockers','standard_labor_krw','standard_expense_krw','blockers','wage_blockers','missing_wages','expense_blockers','material_blockers','wage_source','wage_version_id','wage_freshness','design_date','document_hash','document_version')}

    result['item_costs'] = item_costs(r, inputs)
    if inputs.get('excluded_items'):
        result['excluded_items']=inputs['excluded_items']
        result['draft_item_indices']=inputs['draft_item_indices']
    for kind in ('valve_group','phase_group'):
        if not any(item.get(kind) for item in inputs['items']):
            continue
        by_group={}
        quotes={q['item']:q for q in r['quote_rows'] if q['status']=='itemized'}
        rates={row['role']:row['wage'] for row in r['labor_by_role'] if not row['unresolved_reason']}
        for idx,item in enumerate(inputs['items'],1):
            if group:=item.get(kind):
                current=by_group.setdefault(group,{'title':item[kind+'_title'],'items':[],'days':{},'quantities':{},'held':False})
                current['items'].append(idx)
                current['held']|=idx not in quotes and r['items'][idx-1]['quantity_result']['status']!='resource_quantity_calculated'
                if q:=item.get('group_quantity'):
                    key=(q['phase'],q['unit'])
                    current['quantities'][key]=current['quantities'].get(key,Decimal(0))+Decimal(q['quantity'])
        for current in by_group.values():
            days=current.pop('days')
            current['quantities']=[{'phase':phase,'unit':unit,'quantity':str(q)}
                                   for (phase,unit),q in current['quantities'].items()]
            for row in r['labor_rows']:
                if row['item'] in current['items']:
                    days[row['role']]=days.get(row['role'],Decimal(0))+Decimal(row['applied_days'])
            current['total']=None if current['held'] or any(role not in rates for role in days) else (
                sum(int(qty*Decimal(rates[role]['krw_per_day'])) for role,qty in days.items())+
                sum(quotes[n]['components']['labor'] for n in current['items'] if n in quotes))
        result[kind+'s']=list(by_group.values())
    result['duplicate_groups'] = r.get('duplicate_groups', [])
    result['mixed_scaffold_review'] = r.get('mixed_scaffold_review')
    if inputs.get('export_scope')=='labor':
        result['export_scope']='labor'
        result['known_labor_subtotal_krw']=r['known_labor_subtotal_krw']
    if 'final_cost' in r:
        result['final_cost'] = r['final_cost']
    return result


def draft_schema(c):
    c.execute('CREATE TABLE IF NOT EXISTS ui_drafts (draft_id TEXT PRIMARY KEY,title TEXT NOT NULL,payload_json TEXT NOT NULL,updated_at TEXT NOT NULL)')


def pin_wage(c,d):
    """A saved design keeps the wage version it was calculated with; a later registration cannot change it silently."""
    validate_draft(d)
    if d.get('wage_version_id'):return d
    try:version=select_wages(c,d['design_date'])[0]
    except ValueError:version=None
    return {**d,'wage_version_id':version} if version else d


def save_draft(c,draft_id,d):
    validate_draft(d);draft_id=draft_id or uuid.uuid4().hex
    if not re.fullmatch(r'[a-f0-9]{32}',draft_id):raise ValueError('잘못된 초안 ID')
    with c:
        draft_schema(c)
        c.execute('INSERT INTO ui_drafts VALUES (?,?,?,?) ON CONFLICT(draft_id) DO UPDATE SET title=excluded.title,payload_json=excluded.payload_json,updated_at=excluded.updated_at',(draft_id,d['title'],dumps(d),stamp()))
    return draft_id


def list_drafts(c):
    draft_schema(c);return [dict(x) for x in c.execute('SELECT draft_id,title,updated_at FROM ui_drafts ORDER BY updated_at DESC LIMIT 200')]


def load_draft(c,draft_id):
    draft_schema(c);r=c.execute('SELECT payload_json FROM ui_drafts WHERE draft_id=?',(draft_id,)).fetchone()
    if not r:raise ValueError('초안이 없습니다.')
    return json.loads(r[0])
