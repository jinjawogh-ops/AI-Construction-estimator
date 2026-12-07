"""Source-pinned local calculation proof. No live API, price or production approval.
Only the three reviewed standard entries in the exact reference PDF are enabled.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sqlite3
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from datetime import datetime, timezone
from contextlib import closing
import fitz
import general_conditions
from pdf_source import index, section, norm

D = Decimal
BASE = Path(__file__).resolve().parent
PDF_HASH = '1725eebbb4884f59c9e945727df14436e64d53aa5e09b8fc3aed276b96ecbc5b'
SOURCE_URL = 'https://cost.kict.re.kr/#/notice/file/detail/44862'
ENGINE = '0.2.0-test'
RULE_REVISION = '2026-reference-v1'

SCHEMA = '''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS documents (
    sha256 TEXT PRIMARY KEY, title TEXT NOT NULL, version TEXT NOT NULL,
    original_path TEXT NOT NULL, source_url TEXT NOT NULL, page_count INTEGER NOT NULL,
    latest_status TEXT NOT NULL CHECK(latest_status IN ('unverified','confirmed','outdated')),
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS standard_sections (
    section_id TEXT PRIMARY KEY, document_hash TEXT NOT NULL REFERENCES documents(sha256),
    division TEXT NOT NULL, code TEXT NOT NULL, title TEXT NOT NULL,
    start_page INTEGER NOT NULL, evidence_json TEXT NOT NULL,
    UNIQUE(document_hash,division,code,start_page)
);
CREATE TABLE IF NOT EXISTS calculation_records (
    record_id TEXT PRIMARY KEY, section_id TEXT NOT NULL REFERENCES standard_sections(section_id),
    revision TEXT NOT NULL, status TEXT NOT NULL CHECK(status='source_reviewed_test'),
    payload_json TEXT NOT NULL, reviewed_at TEXT NOT NULL,
    UNIQUE(section_id,revision)
);
CREATE TABLE IF NOT EXISTS ai_drafts (
    draft_id INTEGER PRIMARY KEY, document_hash TEXT NOT NULL REFERENCES documents(sha256),
    status TEXT NOT NULL CHECK(status='unverified'), payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS estimates (
    estimate_id INTEGER PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS item_versions (
    item_version_id INTEGER PRIMARY KEY,
    estimate_id INTEGER NOT NULL REFERENCES estimates(estimate_id),
    work_name TEXT NOT NULL, document_hash TEXT NOT NULL REFERENCES documents(sha256),
    record_id TEXT REFERENCES calculation_records(record_id),
    input_json TEXT NOT NULL, result_json TEXT NOT NULL, engine_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS immutable_record_update BEFORE UPDATE ON calculation_records
BEGIN SELECT RAISE(ABORT,'calculation records are immutable; create a new revision'); END;
CREATE TRIGGER IF NOT EXISTS immutable_record_delete BEFORE DELETE ON calculation_records
BEGIN SELECT RAISE(ABORT,'calculation records are immutable'); END;
'''


def stamp():
    return datetime.now(timezone.utc).isoformat()


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def connect(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decimal(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('numeric value required')
    try:
        result = D(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('invalid numeric value') from None
    if not result.is_finite() or result <= 0:
        raise ValueError('positive finite value required')
    return result


def exact(value):
    return format(value, 'f')


def compact(text):
    return ''.join(text.split())


def note_text(s):
    return compact(' '.join(p['text'] for p in s['pages']))


def prepare_scaffold(s, lifting):
    t = s['tables'][0]['cells']
    require(t[1][4:7] == ['10m이하','10m초과∼\n20m이하','20m초과∼\n30m이하'], 'height header changed')
    indices = [2,4] if lifting else [2,3]
    expected = [['180','150','130'],['190','160','140']] if lifting else [['150','130','110'],['150','130','110']]
    rows = []
    for k,i in enumerate(indices):
        phase = ['install','remove'][k]
        require(t[i][0] == ['설치','해체'][k], 'phase changed')
        require([compact(x) for x in t[i][1].splitlines()] == ['비계공','보통인부'], 'crew header changed')
        require(t[i][2].splitlines() == ['인','인'], 'crew unit changed')
        crew = t[i][3].splitlines()
        require(crew == [['4','1'],['2','2']][k] and t[i][4:7] == expected[k], 'scaffold source values changed')
        resources = [{'name':n,'kind':'labor','unit':'인·일','factor':v,'source_cell':[0,i,3,j]} for j,(n,v) in enumerate(zip(['비계공','보통인부'],crew))]
        if lifting:
            require(compact(t[i+1][1]) == '양중장비' and t[i+1][2:4] == ['대','0.5'], 'lifting row changed')
            resources.append({'name':'양중장비','kind':'equipment','unit':'대·일','factor':t[i+1][3],'source_cell':[0,i+1,3,0]})
        for j,(lo,hi) in enumerate([(0,10),(10,20),(20,30)]):
            rows.append({'phase':phase,'height_gt':lo,'height_le':hi,'daily_output':t[i][j+4],'output_cell':[0,i,j+4,0],'resources':resources})
    notes = note_text(s)
    for required in ['시공량의8%','30m초과','가설계단및방호시설','2-7-9','인력품의2%']:
        require(required in notes, 'scaffold note missing: '+required)
    return {'calculation_type':'daily_crew','quantity_unit':'㎡','rows':rows,
            'conditions':['method','phase','height_m','protection_net','special','quantity'],
            'rules':[{'kind':'multiply_daily_output','condition':'protection_net=false','multiplier':'1.08','evidence':'비고: 비계주위 보호망 미시공 시 시공량 8% 증가'},
                     {'kind':'labor_cost_percentage','rate':'0.02','evidence':'[주] 공구손료 및 경장비 기계경비: 인력품의 2%','implemented':False}],
            'includes':['비계(발판·내부계단 포함)','비계주위 보호망(시공하는 경우)'],
            'separate_review':['가설계단·방호시설','추가 벽 연결재: 2-7-9','높이 30m 초과 별도 산정'] + (['양중장비 규격·단가'] if lifting else []),
            'scope':'한 높이 구간별 시스템비계 설치/해체. 특수조건 추가 할증 미지원.'}


def prepare_insulation(s):
    t = s['tables'][0]['cells']
    require(t[0][1:7] == ['고무발포보온재',None,'발포폴리에틸렌보온재',None,'유리면보온재(글라스울)',None], 'material header changed')
    require(t[1][1:7] == ['보온공(인)','보통인부(인)']*3, 'labor header changed')
    cols = [v.splitlines() for v in t[2]]
    require(len(cols)==7 and all(len(x)==14 for x in cols), 'table alignment failed')
    sizes = [int(v.lstrip('øØ')) for v in cols[0]]
    require(sizes == [15,20,25,32,40,50,65,80,100,125,150,200,250,300], 'diameter list changed')
    # Independently transcribed from the rendered source page; comparison of all 84 factors.
    expected = [
      '014 016 017 020 023 027 029 033 038 046 053 064 073 083',
      '010 011 011 013 016 018 020 022 025 030 035 042 049 055',
      '010 012 012 014 017 019 021 024 027 033 038 045 052 059',
      '007 008 008 010 011 013 014 016 018 022 025 030 035 039',
      '016 018 019 023 026 031 033 038 043 051 060 072 082 093',
      '011 012 013 015 017 020 022 025 028 034 040 048 055 062']
    require(cols[1:] == [['0.'+v for v in s.split()] for s in expected], 'one or more source coefficients differ')
    notes=note_text(s)
    for required in ['보온두께50mm이하','재사용하지아니하는때','절단하여해체','폐기물처리비용은별도계상']:
        require(required in notes, 'insulation note missing: '+required)
    rows=[]
    for m,name in enumerate(['고무발포보온재','발포폴리에틸렌보온재','유리면보온재(글라스울)']):
        for j,size in enumerate(sizes):
            rows.append({'material':name,'diameter_mm':size,'base_quantity':'1','resources':[
              {'name':role,'kind':'labor','unit':'인·일','factor':cols[1+2*m+k][j],'source_cell':[0,2,1+2*m+k,j]}
              for k,role in enumerate(['보온공','보통인부'])]})
    return {'calculation_type':'per_unit','quantity_unit':'m','rows':rows,
      'conditions':['diameter_mm','thickness_mm','material','reuse','cut_removal','special','quantity'],
      'rules':[{'kind':'applicability','max_thickness_mm':50,'reuse':False,'cut_removal':True,'evidence':'4-1-4 [주] ①'}],
      'includes':['보온재 절단 해체'],'separate_review':['비산방지·보호·안전시설 설치비','폐기물 처리비용'],
      'scope':'표에 수록된 규격 및 재질, 두께 50mm 이하, 재사용하지 않는 절단 해체. 특수 할증 미지원.'}


def section_id(digest, division, code, page):
    return f'{digest}:{division}:{code}:{page}'


def seed(pdf, con, search_db):
    digest=hashlib.sha256(pdf.read_bytes()).hexdigest()
    require(digest==PDF_HASH,'different PDF: re-extract and review; no old rules automatically promoted')
    with fitz.open(pdf) as doc, closing(sqlite3.connect(search_db)) as idx:
        require(len(doc)==982,'unexpected page count')
        index(doc,idx,digest)
        entries=[]
        for page,division,code,builder in [(103,'공통','2-7-2',lambda s:prepare_scaffold(s,False)),(104,'공통','2-7-3',lambda s:prepare_scaffold(s,True)),(978,'유지관리','4-1-4',prepare_insulation),(979,'유지관리','4-1-7',None),(732,'기계설비','5-3-1',None)]:
            s=section(doc,idx,page,code)
            entries.append((s,division,builder(s) if builder else None))
        with con:
            con.execute('INSERT OR IGNORE INTO documents VALUES (?,?,?,?,?,?,?,?)',(digest,'2026 건설공사 표준품셈','정오표 1차 반영',str(pdf.resolve()),SOURCE_URL,len(doc),'unverified',stamp()))
            for s,division,payload in entries:
                sid=section_id(digest,division,s['code'],s['start_page'])
                evidence=dumps(s)
                con.execute('INSERT OR IGNORE INTO standard_sections VALUES (?,?,?,?,?,?,?)',(sid,digest,division,s['code'],s['title'],s['start_page'],evidence))
                require(con.execute('SELECT evidence_json FROM standard_sections WHERE section_id=?',(sid,)).fetchone()[0]==evidence,'source extraction changed; new review required')
                if payload:
                    rid=sid+':'+RULE_REVISION
                    con.execute('INSERT OR IGNORE INTO calculation_records VALUES (?,?,?,?,?,?)',(rid,sid,RULE_REVISION,'source_reviewed_test',dumps(payload),stamp()))
                    require(con.execute('SELECT payload_json FROM calculation_records WHERE record_id=?',(rid,)).fetchone()[0]==dumps(payload),'record differs: create a new reviewed revision')
    return digest


def lookup(con, digest, division, code):
    row=con.execute('''SELECT r.*,s.title,s.code,s.division,s.start_page,s.evidence_json FROM calculation_records r JOIN standard_sections s USING(section_id) WHERE s.document_hash=? AND s.division=? AND s.code=? AND r.revision=?''',(digest,division,code,RULE_REVISION)).fetchone()
    if row is None:
        raise ValueError('no reviewed calculation record for this exact document and scope')
    return row,json.loads(row['payload_json'])


def question(key,label,options=None):
    q={'key':key,'label':label}
    if options is not None: q['options']=options
    return q


def pilot_scope_review(code, answers):
    if code in ('2-7-2', '2-7-3'):
        net = answers.get('protection_net')
        phase = {'install':'설치', 'remove':'해체', 'both':'설치·해체'}.get(str(answers.get('phase')), '작업 단계 미확정')
        rows = [
            ('기본품 포함', '비계 본체(발판·내부계단 포함)', phase, 104, '[주] ③'),
            ('별도 산정', '가설계단·방호시설. 별도 보호막이 방호시설에 해당하면 그 작업 범위를 따로 확인합니다.',
             '방호시설 시공 여부는 별도 검토', 104, '[주] ⑤'),
            ('별도 산정', '추가 벽 연결재의 설치·해체는 2-7-9 적용', '추가 설치 여부는 별도 검토', 104, '[주] ⑥'),
            ('별도 산정', '높이 30m 초과의 비계 설치·해체 및 비계안전 보강재',
             f"입력 높이 {answers['height_m']} m" if answers.get('height_m') else '높이 미확정', 104, '[주] ④'),
        ]
        if net is True:
            rows.insert(1, ('기본품 포함', f'비계주위 보호망 {phase} · 같은 범위의 보호망은 별도 계상하지 않습니다.',
                            '보호망 시공 · 원문 일당 시공량', 104, '[주] ③'))
        elif net is False:
            rows.insert(1, ('제외 작업', '비계주위 보호망 시공 범위 제외 · 원문 일당 시공량 × 1.08',
                            '보호망 미시공', 103 if code == '2-7-2' else 104, '비고'))
        else:
            rows.insert(1, ('적용 미확정', '비계주위 보호망 설치·해체 포함 여부를 선택하세요.', '보호망 시공 미확정', 104, '[주] ③'))
    elif code == '4-1-4':
        reuse_answer, cut_answer = answers.get('reuse'), answers.get('cut_removal')
        reuse = '재사용' if reuse_answer is True else '재사용 안 함' if reuse_answer is False else '재사용 미확정'
        cut = '절단 해체' if cut_answer is True else '비절단 해체' if cut_answer is False else '해체 방식 미확정'
        rows = [
            ('기본품 범위', '보온두께 50mm 이하 배관보온재의 비재사용 절단 해체', f'{reuse} · {cut}', 978, '[주] ①'),
            ('별도 산정', '비산방지·보호·안전시설 등의 설치비', '시설 필요 여부는 별도 검토', 978, '[주] ②'),
            ('별도 산정', '폐기물 처리비용', '처리 범위는 별도 검토', 978, '[주] ③'),
        ]
    else:
        return []
    return [{'kind':kind, 'text':detail, 'selection':choice, 'page':page, 'source':f'{code} {note}'}
            for kind, detail, choice, page, note in rows]


from work_intent import INSTALL, REMOVE, SCOPE_LABEL, SCOPE_OPTIONS, classify, pipe_insulation_target, requires_scope, scope_issue, states_reuse

_SCAFFOLD_INSTALL = '(?:' + '|'.join(INSTALL) + ')'
_SCAFFOLD_REMOVE = '(?:' + '|'.join(REMOVE) + ')'
SCAFFOLD_PHASE = f'(?:{_SCAFFOLD_INSTALL}|{_SCAFFOLD_REMOVE})'
_SCAFFOLD_JOIN = r'(?:및|/|·|와|과|후)?'
SCAFFOLD_PAIR = rf'(?:{_SCAFFOLD_INSTALL}{_SCAFFOLD_JOIN}{_SCAFFOLD_REMOVE}|{_SCAFFOLD_REMOVE}{_SCAFFOLD_JOIN}{_SCAFFOLD_INSTALL})'
SCAFFOLD_KINDS = {'시스템비계':'system','강관틀비계':'2-7-4','강관비계':'2-7-1',
                  '수평비계':'2-7-5','강관조립말비계':'2-7-6'}
SCAFFOLD_SPLIT = '여러 작업이 한 품에 들어 있습니다. 비계와 다른 작업을 각각의 품으로 나눠 작업명과 물량을 입력하세요.'


def scaffold_scope_hold(work_name):
    n = re.sub(r'\s+', '', work_name).replace('아시바','비계')
    rest = re.sub(SCAFFOLD_PAIR, '', n)
    return '비계' in n and (bool(re.search(r'및|그리고|와함께|[+,/&·]', rest))
                           or n.count('비계')>1
                           or len(re.findall(SCAFFOLD_PHASE, rest))>1
                           or bool(re.search(r'(?:설치|해체|철거)(?:제외|않|하지않)|(?:미설치|미해체|없음)', n)))


def generic_scaffold_action(work_name):
    """Read a standalone generic scaffold task after an optional location label."""
    name = work_name.strip()
    match = re.search(r'(?<!\S)(?:비계|아시바)(?P<tail>.*)$', name)
    if not match or scaffold_scope_hold(work_name):
        return None
    prefix = norm(name[:match.start()])
    if (re.search(SCAFFOLD_PHASE + r'|교체|보수|임대|운반|용접|취부|시스템|강관|수평|조립말|브라켓', prefix)
            or '(' in prefix or ')' in prefix):
        return None
    tail = re.sub(r'\s+', '', match['tail'])
    return tail if re.fullmatch(rf'(?:{SCAFFOLD_PAIR}|{SCAFFOLD_PHASE})?(?:작업|공사)?', tail) else None


def ambiguous_scaffold(work_name):
    return generic_scaffold_action(work_name) is not None


def named_scaffold_kind(work_name):
    name = norm(work_name)
    return next((kind for label,kind in SCAFFOLD_KINDS.items() if label in name), None)


def pilot_work_name(work_name, selection, scaffold_kind=None):
    if selection == 'scaffold':
        action = generic_scaffold_action(work_name)
        legacy_generic = norm(work_name).startswith('비계') and scaffold_kind is None
        if action is not None and (scaffold_kind == 'system' or legacy_generic):
            return '시스템비계' + action
    if selection == 'insulation' and re.fullmatch(r'보온(?:재)?(?:해체|철거)(?:작업|공사)?', re.sub(r'\s+', '', work_name)):
        return '배관' + work_name.strip()
    return work_name


def evaluate(con,digest,work_name,answers,*,mixed_review=None):
    if isinstance(answers,dict) and (issue:=answers.get('_ui_phase_hold') or answers.get('_ui_valve_hold')):
        from direct_quote import RESULT
        return {**RESULT,'status':'review_required','division':None,'code':None,
                'standard_title':'작업 단계 미확정','blockers':[issue]}
    out = _evaluate(con,digest,work_name,answers,mixed_review=mixed_review)
    integrated = (any(word in norm(work_name) for word in ('비계','아시바')) and
                  (out['code'] or '').startswith('2-7-') and not scaffold_scope_hold(work_name))
    answer = answers.get('work_scope')
    issue = scope_issue(work_name, answer, integrated)
    if issue:
        out.pop('mixed_candidate',None)
        out.update(status='review_required', resources=[])
        if issue not in out['blockers']:
            out['blockers'].append(issue)
    if requires_scope(work_name) or answer is not None:
        q = {**question('work_scope', SCOPE_LABEL, SCOPE_OPTIONS), 'kind':'select'}
        if 'question_schema' in out:
            out['question_schema'].insert(0,q)
        if issue:
            out['questions'].insert(0,q)
    conflicts = answers.get('_ui_quantity_conflicts')
    if isinstance(conflicts, list) and conflicts:
        out.pop('mixed_candidate',None)
        out.pop('general_conditions', None)
        out.update(status='review_required', resources=[], quantity_conflicts=conflicts)
        out['blockers'].extend(c['message'] for c in conflicts)
    return out


def _evaluate(con,digest,work_name,answers,*,mixed_review=None):
    from small_quantity import apply as apply_small_quantity
    if not isinstance(answers,dict): raise ValueError('answers must be a JSON object')
    if not con.execute('SELECT 1 FROM documents WHERE sha256=?',(digest,)).fetchone(): raise ValueError('unknown source version')
    if digest != PDF_HASH:
        from source_registry import calculation_version
        from standard_rules import evaluate_rule
        calculation_version(con, digest)
        out = apply_small_quantity(evaluate_rule(con,digest,work_name,{**answers,'_require_pin':True}), answers)
        if answers.get('general_conditions') or answers.get('special') != ['해당 없음']:
            from source_registry import common_policy  # TASK-011C P3: only an approved per-version 1-4 policy; never the 2026 rates by default
            policy = common_policy(con, digest, 'general')
            if policy is None:
                out['status']='review_required';out['resources']=[]
                out['blockers'].append('이 원문 버전의 공통 일반 할증(1-4) 정책이 승인되지 않아 계산을 차단합니다. 원문 관리에서 정책을 대조·승인하세요.')
                return out
            return general_conditions.apply(out,answers,policy)
        return out
    if scaffold_scope_hold(work_name):
        answers = {**answers, '_ui_routing_hold':True}
    if answers.get('rule_key') is not None:  # TASK-004: a person-reviewed registered rule, chosen explicitly
        from standard_rules import evaluate_rule
        return general_conditions.apply(apply_small_quantity(evaluate_rule(con,digest,work_name,answers),answers,mixed_review=mixed_review),answers)
    selection = answers.get('pilot_standard')
    n=norm(pilot_work_name(work_name, selection, answers.get('scaffold_kind')))
    questions=[]; blockers=[]; resources=[]; record=None; payload=None; code=None; division=None; cost_questions=[]
    def choose(k,label,options):
        v=answers.get(k)
        # Strict bool handling: Python 0/1 must not masquerade as false/true.
        if not any(type(v) is type(o) and v==o for o in options):
            questions.append(question(k,label,options)); return None
        return v
    def number(k,label):
        try: return decimal(answers.get(k))
        except ValueError: questions.append(question(k,label)); return None
    special=answers.get('special')
    allowed_special=general_conditions.SPECIAL
    if not isinstance(special,list) or not special or any(v not in allowed_special for v in special) or len(set(special))!=len(special) or (('해당 없음' in special or '확인 필요' in special) and len(special)!=1) or '확인 필요' in special:
        questions.append(question('special','특수 작업조건 확인(해당 없음/확인 필요는 단독 선택)',allowed_special))
    # This is deliberately an explicit pilot dispatcher, NOT general RAG or automatic interpretation.
    if answers.get('_ui_routing_hold') is True or selection == 'hold':
        blockers.append(SCAFFOLD_SPLIT if scaffold_scope_hold(work_name) else '자동 품셈 연결 보류: 작업범위 또는 품셈 적용조건 확인 필요')
    elif ('시스템비계' in n and answers.get('scaffold_kind') in (None,'system')
          and not any(x in n for x in ['강관','강관틀','임대','운반','브라켓'])):
        method=choose('method','작업방식',['manual','lifting'])
        phase=choose('phase','설치/해체 범위',['install','remove','both'])
        named_phase=classify(work_name)
        if named_phase in ('install','remove','both') and phase and phase!=named_phase:
            blockers.append('작업명과 선택한 비계 설치·해체 범위가 다릅니다. 작업 범위를 다시 확인하세요.')
        height=number('height_m','해당 구간 높이(m)')
        net=choose('protection_net','비계주위 보호망 시공 여부',[True,False])
        if height is not None and height>D(30): blockers.append('30m 초과: 별도 산정')
        phases=['install','remove'] if phase=='both' else [phase] if phase else []
        quantities={p:number(p+'_m2',('설치' if p=='install' else '해체')+' 물량(㎡)') for p in phases}
        if method:
            code='2-7-2' if method=='manual' else '2-7-3'; division='공통'
            record,payload=lookup(con,digest,division,code)
        if method=='lifting' and not isinstance(answers.get('equipment_spec'),str):
            cost_questions.append(question('equipment_spec','현장 작업조건과 안전율을 고려하여 선정한 양중장비 규격'))
        elif method=='lifting' and answers.get('equipment_spec','').strip() in ('','확인 필요','미확정'):
            cost_questions.append(question('equipment_spec','양중장비 규격 확인'))
        if not questions and not blockers and record:
            with localcontext() as ctx:
                ctx.prec=40
                for p in phases:
                    row=next(r for r in payload['rows'] if r['phase']==p and D(r['height_gt'])<height<=D(r['height_le']))
                    factor=next(r['multiplier'] for r in payload['rules'] if r['kind']=='multiply_daily_output')
                    rate=D(row['daily_output'])*(D(factor) if net is False else D(1))
                    days=quantities[p]/rate
                    for res in row['resources']:
                        resources.append({**res,'phase':p,'quantity':exact(quantities[p]),'quantity_unit':'㎡','daily_output':exact(rate),'base_daily_output':row['daily_output'],'output_cell':row['output_cell'],'amount':exact(days*D(res['factor']))})
    elif pipe_insulation_target(work_name, allow_generic=selection=='insulation') and classify(work_name,answers.get('work_scope'))=='remove':
        code='4-1-4'; division='유지관리'; record,payload=lookup(con,digest,division,code)
        reuse=choose('reuse','보온재 재사용을 고려하는가?',[True,False])
        cut=choose('cut_removal','절단하여 해체하는 작업인가?',[True,False])
        diameter=number('diameter_mm','배관 규격(mm)')
        thickness=number('thickness_mm','보온두께(mm)')
        material=choose('material','보온재 종류',['고무발포보온재','발포폴리에틸렌보온재','유리면보온재(글라스울)'])
        quantity=number('quantity_m','해체 물량(m)')
        rule=next(r for r in payload['rules'] if r['kind']=='applicability')
        if states_reuse(work_name) or (reuse is not None and reuse is not rule['reuse']) or (cut is not None and cut is not rule['cut_removal']) or (thickness is not None and thickness>D(rule['max_thickness_mm'])):
            blockers.append('4-1-4는 50 mm 이하 보온재를 재사용하지 않고 절단 해체하는 기준입니다. 기존 보온재 재사용·비절단 또는 두께 초과는 4-1-7 [주]① 등의 별도 적용 근거를 검토할 때까지 보류합니다.')
        if diameter is not None and diameter not in [D(r['diameter_mm']) for r in payload['rows']]:
            blockers.append('표에 없는 배관 규격: 비례·외삽 금지')
        if not questions and not blockers:
            row=next(r for r in payload['rows'] if D(r['diameter_mm'])==diameter and r['material']==material)
            with localcontext() as ctx:
                ctx.prec=40
                for res in row['resources']:
                    resources.append({**res,'phase':'remove','quantity':exact(quantity),'quantity_unit':'m','base_quantity':row['base_quantity'],'amount':exact(quantity/D(row['base_quantity'])*D(res['factor']))})
    else:
        blockers.append('이 작업의 자동 품셈 적용은 아직 미지원: 원문·RAG 후보 검토 필요')
        if '익스팬션조인트' in n:
            blockers.append('5-3-1의 규격 및 구조 조건 검토, 철거는 4-1-7의 주석 확인. 대체 품셈 자동 선택 금지')
    out = {'status':'resource_quantity_calculated' if resources else 'review_required' if blockers else 'needs_answers',
      'document_hash':digest,'record_id':record['record_id'] if record else None,'code':code,'division':division,
      'standard_title':record['title'] if record else None,'source_pdf_pages':[p['pdf_page'] for p in json.loads(record['evidence_json'])['pages']] if record else [],
      'questions':questions,'blockers':blockers,'resources':resources,
      'cost_questions':cost_questions,'cost_status':'unresolved','total_cost':None,
      'includes':payload['includes'] if payload else [],'separate_review':payload['separate_review'] if payload else [],
      'work_scope_review':pilot_scope_review(code, answers) if payload else [],
      'pending_cost_rules':[r for r in payload['rules'] if r.get('implemented') is False] if payload else [],
      'engine_version':ENGINE,'latest_status':con.execute('SELECT latest_status FROM documents WHERE sha256=?',(digest,)).fetchone()[0],
      'note':'Source-reviewed TEST scope only. Not a completed design or official approval.'}
    return general_conditions.apply(apply_small_quantity(out,answers),answers)


def store_draft(con,digest,obj):
    # No promotion or execution interface. This also accepts the previous LG test JSON.
    require(isinstance(obj,dict),'draft must be a JSON object')
    with con:
        return con.execute('INSERT INTO ai_drafts(document_hash,status,payload_json,created_at) VALUES (?,?,?,?)',(digest,'unverified',dumps(obj),stamp())).lastrowid


def create_estimate(con,title):
    with con:
        return con.execute('INSERT INTO estimates(title,created_at) VALUES (?,?)',(title,stamp())).lastrowid


def save_item(con,estimate_id,digest,work_name,answers):
    result=evaluate(con,digest,work_name,answers)
    with con:
        id_=con.execute('INSERT INTO item_versions(estimate_id,work_name,document_hash,record_id,input_json,result_json,engine_version,created_at) VALUES (?,?,?,?,?,?,?,?)',(estimate_id,work_name,digest,None if result.get('rule_id') else result['record_id'],dumps(answers),dumps(result),ENGINE,stamp())).lastrowid
    return id_,result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,default=BASE/'calculation_test.sqlite')
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('init');p.add_argument('pdf',type=Path)
    p=sub.add_parser('calculate');p.add_argument('input',type=Path)
    p=sub.add_parser('draft');p.add_argument('input',type=Path)
    p=sub.add_parser('show');p.add_argument('item_id',type=int)
    args=parser.parse_args()
    with closing(connect(args.db)) as con:
        if args.command=='init':
            seed(args.pdf,con,args.db.with_name(args.db.stem+'_search.sqlite'))
            result={'source':PDF_HASH,'records':con.execute('SELECT COUNT(*) FROM calculation_records').fetchone()[0],'source_sections':con.execute('SELECT COUNT(*) FROM standard_sections').fetchone()[0],'latest_status':'unverified'}
        elif args.command=='calculate':
            data=json.loads(args.input.read_text(encoding='utf-8-sig'))
            eid=data.get('estimate_id') or create_estimate(con,data.get('estimate_title','기술 시험'))
            iid,result=save_item(con,eid,PDF_HASH,data['work_name'],data['answers'])
            result={'estimate_id':eid,'item_version_id':iid,**result}
        elif args.command=='draft':
            result={'draft_id':store_draft(con,PDF_HASH,json.loads(args.input.read_text(encoding='utf-8-sig'))),'status':'unverified','calculation_access':False}
        else:
            row=con.execute('SELECT * FROM item_versions WHERE item_version_id=?',(args.item_id,)).fetchone()
            if row is None: raise SystemExit('item version not found')
            result={**dict(row),'input':json.loads(row['input_json']),'result':json.loads(row['result_json'])}
            result.pop('input_json'); result.pop('result_json')
        print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
