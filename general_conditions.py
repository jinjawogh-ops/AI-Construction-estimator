"""TASK-004B: source-reviewed 2026 general labor conditions, evaluated locally.

The tables below are transcribed from the rendered registered original, not model
estimates. They are restricted to this document hash. Each item's decisions and
source references are frozen in the existing calculation/run snapshot.
"""
from decimal import Decimal as D, InvalidOperation, localcontext
import re

SOURCE = '1725eebbb4884f59c9e945727df14436e64d53aa5e09b8fc3aed276b96ecbc5b'
VERSION = 'general-2026-v1'
HEIGHT = {'scaffold': ('0', '5', '8', '12', '16', '20'), 'lift': ('0', '4', '6', '8', '10', '12')}
TIME = ((2, '50'), (3, '35'), (4, '25'), (5, '20'), (6, '15'))
ENV = ('협소', '작업간섭', '동시작업', '소음·진동', '위험')
IMPACTS = ('작업자 이동 제한', '자재 운반 제한', '공구 사용 제한', '동시 작업 간섭', '기타')
EXTENTS = {'whole': '이 작업단계의 전체 물량', 'part_adjusted': '일부 영향 · 이 작업단계 전체에 사용할 조정률 검토',
           'part_separate': '일부 영향 · 해당 구간 물량을 별도 품으로 분리'}
LABELS = {'security': '통제보안지역', 'height': '고소작업', 'time': '작업시간 제한',
          'special': '중요기기 특수작업', 'environment': '기타 작업환경'}
PAGES = {'security': 80, 'height': 84, 'time': 85, 'special': 86, 'environment': 86}
CODES = {'security': '1-4-3', 'height': '1-4-5', 'time': '1-4-6', 'special': '1-4-7', 'environment': '1-4-7'}
SPECIAL_MAP = {'고소작업': {'height'}, '협소작업': {'environment'}, '출입·작업시간 통제': {'security', 'time'},
               '출입통제': {'security'}, '설비 사용 중단': {'time'}, '중요기기 작업': {'special'},
               '작업간섭': {'environment'}, '동시작업': {'environment'}, '소음·진동': {'environment'}, '위험': {'environment'}}
SPECIAL = [*SPECIAL_MAP, '중량물 취급', '야간작업', '해당 없음', '확인 필요']
ENV_FACTS = {condition: '협소작업' if condition == '협소' else condition for condition in ENV}
PHASE_NAMES = {'install': '설치', 'remove': '해체', 'install_remove': '설치·해체'}
SCAFFOLD_STANDARDS = {'2-7-1','2-7-2','2-7-3','2-7-4','2-7-5','2-7-6'}


def guided_configs(guide):
    """Convert the user's guided review into the existing per-phase calculation inputs."""
    if not isinstance(guide, dict):
        return {}
    mode = guide.get('mode')
    if mode == 'shared':
        shared = guide.get('shared')
        checks = guide.get('checks')
        if not isinstance(shared, dict) or not isinstance(checks, dict):
            return {}
        phases = {phase: {**shared, 'scope_confirmed': checks.get(phase) is True or
                         (guide.get('compact') is True and checks.get('both') is True)}
                  for phase in ('install', 'remove')}
    elif mode == 'separate':
        phases = guide.get('phases')
        if not isinstance(phases, dict) or not all(isinstance(c, dict) for c in phases.values()):
            return {}
    else:
        return {}
    return {phase: {**config, 'reviewer': guide.get('reviewer'), 'guided': True, 'scope_mode': mode,
                    **({'source_review': True} if guide.get('source_review') is True else {})}
            for phase, config in phases.items()}


def number(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('실제 수치를 입력하세요.')
    try:
        n = D(str(value))
    except InvalidOperation:
        raise ValueError('숫자 형식이 아닙니다.') from None
    if not n.is_finite():
        raise ValueError('유한한 수치가 필요합니다.')
    return n


def height_percent(method, height, rates=HEIGHT, bounds=None):
    h = number(height)
    if method not in HEIGHT or h < 0 or h >= 60:
        raise ValueError('기설치 비계/고소작업차와 0 이상 60m 미만 실제 작업 높이만 지원합니다. 60m 경계·초과·특수 고소작업은 보류합니다.')
    edges = (bounds or {}).get(method+'_bounds', (10,20,30,40,50,60))
    return next(D(rate) for limit,rate in zip(edges,rates[method],strict=True) if h < D(limit))


def time_percent(hours, rates=TIME):
    h = number(hours)
    if not 0 < h <= 6:
        raise ValueError('작업시간 제한 표의 0 초과 6시간 이하만 지원합니다. 표 밖 시간은 임의 보간하지 않습니다.')
    return next(D(p) for limit, p in rates if h <= limit)


def special_covered(answers):
    configs, special = answers.get('general_conditions'), answers.get('special')
    return bool(isinstance(configs, dict) and configs and isinstance(special, list)
                and not review_issues(configs, None, special=special))


def valid_list(values, allowed):
    return isinstance(values, list) and all(isinstance(v, str) and v in allowed for v in values) and len(set(values)) == len(values)


def impact_choices(value):
    return [value] if isinstance(value, str) and value else value


def has_reason(value):
    return isinstance(value, str) and 0 < len(value.strip()) and len(value) <= 1000


def site_issues(configs, special, add):
    """Compare declared facts, confirmed phase assignments and individual decisions."""
    if not valid_list(special, SPECIAL) or not special or '확인 필요' in special or ('해당 없음' in special and len(special) != 1):
        add(None, None, 'special', '최초 현장조건을 확인하세요.')
        return
    facts = set(special) - {'해당 없음'}
    for fact in sorted(facts - SPECIAL_MAP.keys()):
        add(None, None, 'special', f'{fact} 조건은 별도 산정이 필요합니다. 선택한 실제 조건을 보존합니다.')
    assigned, scopes_complete = set(), True
    for phase, config in configs.items():
        if not isinstance(config, dict) or not isinstance(config.get('entries'), list):
            continue
        scope = config.get('site_facts')
        if config.get('scope_mode') == 'shared' or ('site_facts' not in config and (len(configs) == 1 or not facts)):
            expected = facts
        elif not valid_list(scope, facts):
            scopes_complete = False
            add(phase, None, 'site_facts', f'{PHASE_NAMES[phase]}에 실제로 해당하는 최초 현장조건을 선택하세요. 조건이 없는 단계도 확인이 필요합니다.')
            continue
        else:
            expected = set(scope)
        assigned.update(expected)
        covered = set()
        for i, entry in enumerate(config['entries']):
            if not isinstance(entry, dict) or not isinstance(entry.get('kind'), str):
                continue
            kind, decision = entry['kind'], entry.get('applies')
            if kind == 'environment':
                conditions = entry.get('conditions', [])
                excluded = entry.get('excluded_conditions', [])
                if not valid_list(conditions, ENV) or not valid_list(excluded, ENV) or set(conditions) & set(excluded):
                    add(phase, i, 'conditions', '실제 작업환경을 적용·미적용에 중복 없이 배정하세요.')
                    continue
                matched = {ENV_FACTS[c] for c in conditions + excluded}
                if matched - expected:
                    add(phase, i, 'conditions', '이 단계에서 선택하지 않은 환경: ' + ', '.join(sorted(matched - expected)))
                if decision == 'yes' and not conditions:
                    add(phase, i, 'conditions', '적용할 실제 작업환경을 선택하세요.')
                if excluded and (decision != 'yes' or not has_reason(entry.get('exclusion_reason'))):
                    add(phase, i, 'exclusion_reason', '별도로 미적용한 환경의 판단 근거를 1000자 이내로 입력하세요.')
                if expected.intersection(ENV_FACTS.values()) - matched:
                    add(phase, i, 'conditions', '이 단계에서 검토가 빠진 환경: ' + ', '.join(sorted(expected.intersection(ENV_FACTS.values()) - matched)))
                if decision == 'unknown' and not matched:
                    continue
            else:
                matched = {f for f in expected if kind in SPECIAL_MAP.get(f, ())}
                if decision == 'yes' and not matched:
                    add(phase, i, 'applies', '이 단계에서 선택한 실제 조건과 할증 항목이 일치해야 합니다.')
            covered.update(matched)
            if matched & expected and decision == 'no' and not has_reason(entry.get('reason')):
                add(phase, i, 'reason', '이 단계의 실제 조건에 할증을 적용하지 않는 판단 근거를 1000자 이내로 입력하세요.')
        for fact in sorted((expected & SPECIAL_MAP.keys()) - covered):
            kind = next(iter(SPECIAL_MAP[fact])) if len(SPECIAL_MAP[fact]) == 1 else None
            if kind == 'environment' and any(isinstance(e, dict) and e.get('kind') == kind for e in config['entries']):
                continue  # Report a precise environment field above.
            add(phase, None, 'entries', f'{fact}의 적용·미적용·확인 필요와 판단 근거를 검토하세요.')
    for fact in sorted((facts & SPECIAL_MAP.keys()) - assigned) if scopes_complete else ():
        for phase in configs:
            add(phase, None, 'site_facts', f'최초에 선택한 {fact}의 작업 단계가 확인되지 않았습니다.')


def structured_environment(entry, values=None):
    """Keep explicit field answers alongside the composed source review."""
    conditions, impacts, extent = entry.get('conditions'), impact_choices(entry.get('impact')), entry.get('extent')
    issues = []
    if not conditions or not isinstance(conditions, list) or any(v not in ENV for v in conditions) or len(set(conditions))!=len(conditions):
        issues.append(('conditions', '실제 작업환경을 중복 없이 선택하세요.'))
    if not impacts or not valid_list(impacts, IMPACTS):
        issues.append(('impact', '실제 영향을 하나 이상 중복 없이 선택하세요. 예를 들어 작업자 이동 제한을 선택할 수 있습니다.'))
    elif '기타' in impacts and not has_reason(entry.get('reason')):
        issues.append(('reason', '기타 영향을 설명하세요. 예를 들어 장비 통행이 제한되는 구간을 적습니다.'))
    if entry.get('reduced_ability') is not True:
        issues.append(('reduced_ability', '작업능력 저하가 있어야 적용합니다. 저하가 없다면 미적용을 선택하고 그 판단 근거를 남기세요.'))
    if not isinstance(extent, str) or extent not in EXTENTS:
        issues.append(('extent', '영향받는 작업 범위를 선택하세요.'))
    elif extent == 'part_separate':
        issues.append(('extent', '영향 구간 물량을 별도 품으로 나누고 그 품에서 할증을 검토하세요.'))
        return issues
    mode = entry.get('mode')
    if mode == 'composite':
        cap = D((values or {}).get('environment',['50'])[0])
        adjustment = str(entry.get('adjustment_reason') or '')
        if extent == 'whole' and len(adjustment)>1000:
            issues.append(('adjustment_reason', '조정 근거는 1000자 이내로 입력하세요.'))
        try:
            percent = number(entry.get('percent'))
        except ValueError:
            percent = None
        if percent is None:
            issues.append(('percent', '원문과 실제 영향을 검토한 적용률을 입력하세요.'))
        elif not D(0) < percent <= cap:
            issues.append(('percent', f'적용률을 0% 초과, 원문 표의 {cap}% 이하로 입력하세요.'))
        elif extent == 'part_adjusted' and percent == cap:
            issues.append(('percent', f'일부 영향의 단계 전체 조정률은 {cap}% 미만으로 검토하거나 물량을 나누세요.'))
        elif extent == 'whole' and percent < cap and not adjustment.strip():
            issues.append(('adjustment_reason', f'{cap}% 미만을 적용하는 실제 현장조건과 조정 근거를 입력하세요.'))
        if extent == 'part_adjusted' and entry.get('partial_basis') != 'reviewed_stage_rate':
            issues.append(('partial_basis', '일부 구간의 영향을 반영한 단계 전체 조정률인지 확인하세요.'))
        multiple_conditions = isinstance(conditions, list) and len(conditions) > 1
        multiple_impacts = valid_list(impacts, IMPACTS) and len(impacts) > 1
        if (multiple_conditions or multiple_impacts) and entry.get('composite_reviewed') is not True:
            issues.append(('composite_reviewed', '복수 작업환경 또는 실제 영향을 종합 검토했는지 확인하세요.'))
    elif mode == 'time':
        try:
            hours = number(entry.get('hours'))
        except ValueError:
            hours = None
        limit = D((values or {}).get('time_bounds', [t for t,_ in TIME])[-1])
        if hours is None or not D(0) < hours <= limit:
            issues.append(('hours', f'준비·대기를 뺀 실제 점유 가능시간을 0시간 초과 {limit}시간 이하로 입력하세요.'))
        if entry.get('excludes_preparation_wait') is not True:
            issues.append(('excludes_preparation_wait', '시간에서 준비와 대기를 제외했는지 확인하세요.'))
        if extent == 'part_adjusted':
            issues.append(('extent', '시간 기준은 해당 구간 물량을 별도 품으로 분리해 검토하세요.'))
    else:
        issues.append(('mode', '현장환경 종합 판단 또는 1-4-6 시간 기준을 선택하세요.'))
    return issues


def environment_condition_issues(entry, cap):
    reviews = entry.get('condition_reviews')
    if reviews is None:
        return []
    if not isinstance(reviews, dict) or set(reviews) - set(ENV):
        return [('conditions', '환경별 검토 입력 형식을 확인하세요.')]
    issues = []
    for field, expected in (('conditions', 'apply' if entry.get('applies')=='yes' else 'exclude'),
                            ('excluded_conditions', 'exclude')):
        conditions = entry.get(field, [])
        if not valid_list(conditions, ENV):
            continue
        for condition in conditions:
            if not isinstance(condition,str) or condition not in ENV:
                continue
            base = f'condition_reviews.{condition}.'
            review = reviews.get(condition)
            if not isinstance(review, dict):
                review = {}
            if review.get('decision') != expected:
                issues.append((base+'decision', f'{condition}: 환경 판단을 적용·미적용 목록과 일치시키세요. 별도 검토는 보류합니다.'))
            if not has_reason(review.get('basis')):
                issues.append((base+'basis', f'{condition}: 현장과 원문에 따른 판단 근거를 입력하세요.'))
            if not has_reason(review.get('scope')):
                issues.append((base+'scope', f'{condition}: 영향 작업과 물량 및 단위를 확인하세요.'))
            if review.get('overlap') not in (('combined','independent') if expected=='apply' else ('included','none')):
                issues.append((base+'overlap', f'{condition}: 품셈 포함 또는 동일 영향의 중복 검토를 확인하세요.'))
            if expected=='apply':
                try:
                    if not 0 < number(review.get('percent')) <= cap:
                        raise ValueError()
                except ValueError:
                    issues.append((base+'percent', f'{condition}: 조건별 검토율을 0% 초과 {cap}% 이하로 입력하세요.'))
    return issues


def rate_basis_issues(entry):
    if entry.get('kind')!='environment' or entry.get('applies')!='yes' or entry.get('mode')!='composite':
        return []
    try:
        rate=number(entry.get('percent'))
    except ValueError:
        return []
    compared=[]
    reviews=entry.get('condition_reviews')
    conditions=entry.get('conditions')
    for condition in conditions if valid_list(conditions,ENV) and isinstance(reviews,dict) else ():
        review=reviews.get(condition,{})
        if isinstance(review,dict) and review.get('decision')=='apply':
            try:
                compared.append(number(review.get('percent')))
            except ValueError:
                continue
    # Independent effects may be compared with their sum, not each rate.
    # Overlapping or incompletely reviewed effects still require explanation.
    independent = (len(compared) > 1 and len(compared) == len(conditions)
                   and all(reviews[c].get('overlap') == 'independent' for c in conditions)
                   and all(has_reason(reviews[c].get('scope')) for c in conditions)
                   and len({reviews[c]['scope'].strip() for c in conditions}) == 1)
    different = (sum(compared, D(0)) != rate if independent else
                 len(compared) > 1 or any(value != rate for value in compared))
    fields=[]
    for field in ('adjustment_reason','reason'):
        stated=re.findall(r'(\d+(?:\.\d+)?)\s*%\s*(?:를\s*)?적용',str(entry.get(field) or ''))
        if stated and number(stated[-1])!=rate:
            fields.append((field,'근거에 적은 적용률을 현재 적용률과 일치시키세요.'))
    if different and not has_reason(entry.get('rate_difference_reason')):
        fields.append(('rate_difference_reason','환경별 검토율과 적용률이 다른 이유를 기록하세요.'))
    if entry.get('adjustment_reason') or entry.get('partial_basis') or different:
        try:
            bound=number(entry.get('rate_basis_percent'))==rate
        except ValueError:
            bound=False
        if not bound:
            fields.append(('rate_basis_confirmed','현재 적용률에 조정 근거와 검토율 차이 설명이 맞는지 다시 확인하세요.'))
    return fields


def review_issues(configs, code, phases=(), values=None, *, special=None):
    """Field addresses shared by calculation and both input modes."""
    issues = []
    def add(phase, index, field, message):
        issues.append(dict(phase=phase, index=index, field=field, key=field, message=message))

    if not isinstance(configs,dict) or not configs or set(configs) - {'install','remove','install_remove'} or phases and set(configs)!=set(phases):
        add(None,None,'mode','실제 설치·해체 범위에 맞는 할증 조건을 선택하세요.')
        return issues
    if special is not None:
        site_issues(configs, special, add)
    values = values or {}
    times = tuple((D(limit), rate) for limit,rate in zip(values.get('time_bounds',[t for t,_ in TIME]),values.get('time',[p for _,p in TIME]),strict=True))
    heights = {method:values.get(method,rates) for method,rates in HEIGHT.items()}
    required_flags = {
        'security': [('actual_restriction','출입·작업 통제로 실제 작업시간이 줄어드는지 확인하세요.')],
        'height': [('working_position_confirmed','기설치 비계 위 또는 고소작업차 탑승 상태에서의 작업 높이인지 확인하세요.')],
        'time': [('qualifying_restriction','휴전·단수·선로사용중지 등 실제 작업시간의 제한 사유를 확인하세요. 야간이라는 사실만으로 적용할 수 없습니다.'),
                 ('excludes_preparation_wait','입력한 시간에서 준비·대기를 제외했는지 확인하세요.')],
        'special': [('important_equipment','중요기기 작업 또는 특별한 시방·공법에 특수 기술과 안전관리가 필요한지 확인하세요.')],
    }
    for phase, config in configs.items():
        if not isinstance(config,dict) or not isinstance(config.get('entries'),list):
            add(phase,None,'entries','할증 작업환경 목록을 확인하세요.')
            continue
        if config.get('guided') is True:
            for field,msg in [('others_none','선택한 조건 외에 다른 조건이 없는지 확인하세요.'),
                              ('scope_confirmed','두 작업에 같은 조건과 범위가 적용되는지 확인하세요.'),
                              ('source_confirmed','원문 범위와 개별 품셈 보정과의 중복 여부를 확인하세요.')]:
                if (field=='scope_confirmed' and config.get('scope_mode')!='shared' or
                    field=='source_confirmed' and config.get('source_review') is not True):
                    continue
                if config.get(field) is not True:add(phase,None,field,msg)
        if not isinstance(config.get('reviewer'),str) or not config['reviewer'].strip() or len(config['reviewer'])>100:
            add(phase,None,'reviewer','검토자 이름을 100자 이내로 입력하세요.')
        if config.get('confirmed') is not True:
            add(phase,None,'confirmed','입력한 판단 근거와 적용 조건을 최종 확인하세요.')
        seen, effects = set(), set()
        for i,entry in enumerate(config['entries']):
            if not isinstance(entry,dict) or not isinstance(entry.get('kind'),str) or entry['kind'] not in LABELS:
                add(phase,i,'kind','지원하는 일반 할증 종류를 선택하세요.');continue
            kind=entry['kind']
            if kind in seen:add(phase,None,'entries','같은 할증 종류를 한 번만 선택하세요.')
            seen.add(kind)
            if entry.get('applies') not in ('yes','no'):
                add(phase,i,'applies','이 작업에 적용할지 확인하세요.');continue
            if kind=='environment':
                cap=D(values.get('environment',['50'])[0])
                for field,msg in environment_condition_issues(entry,cap):
                    add(phase,i,field,msg)
                for field,msg in rate_basis_issues(entry):
                    add(phase,i,field,msg)
            if entry['applies']=='no':
                reason=entry.get('reason')
                if len(str(reason or ''))>1000 or config.get('guided') and (not isinstance(reason,str) or not reason.strip()):
                    add(phase,i,'reason','실제 조건이 있지만 할증을 적용하지 않는 판단 근거를 1000자 이내로 입력하세요.')
                continue
            reason=entry.get('reason')
            structured=kind=='environment' and entry.get('structured') is True
            if (not structured and (not isinstance(reason,str) or not reason.strip())) or len(str(reason or ''))>1000:
                add(phase,i,'reason','실제 작업조건과 판단 근거를 1000자 이내로 입력하세요.')
            for field,msg in required_flags.get(kind,()):
                if entry.get(field) is not True:add(phase,i,field,msg)
            if kind=='height':
                if code in SCAFFOLD_STANDARDS:
                    add(phase,None,'entries','비계 자체의 설치·해체 높이는 기설치 비계 위 고소작업에 해당하지 않습니다.')
                if entry.get('method') not in ('scaffold','lift'):
                    add(phase,i,'method','이미 설치된 비계 위 또는 고소작업차 탑승 중 작업하는 위치를 선택하세요.')
                else:
                    try: height_percent(entry['method'],entry.get('height_m'),heights,values)
                    except ValueError as ex:add(phase,i,'height_m',str(ex))
            if kind=='time' or kind=='environment' and entry.get('mode')=='time' and not structured:
                try: time_percent(entry.get('hours'),times)
                except ValueError as ex:add(phase,i,'hours',str(ex))
                if kind=='environment' and entry.get('excludes_preparation_wait') is not True:
                    add(phase,i,'excludes_preparation_wait','작업 가능시간에서 준비·대기를 제외했는지 확인하세요.')
            if kind=='special':
                lower,upper=map(D,values.get('special',['5','10']))
                try:
                    if not lower<=number(entry.get('percent'))<=upper:raise ValueError()
                except ValueError:add(phase,i,'percent',f'감독자가 근거를 확인한 {lower}~{upper}%를 입력하세요.')
            if structured:
                for field,msg in structured_environment(entry,values):add(phase,i,field,msg)
            elif kind=='environment':
                conditions=entry.get('conditions')
                if not isinstance(conditions,list) or not conditions or any(x not in ENV for x in conditions) or len(set(conditions))!=len(conditions):
                    add(phase,i,'conditions','실제 작업환경을 중복 없이 선택하세요.')
                if entry.get('reduced_ability') is not True:add(phase,i,'reduced_ability','작업능력 저하를 확인하세요.')
                if entry.get('mode') not in ('time','composite'):add(phase,i,'mode','산정 방식을 선택하세요.')
                if entry.get('mode')=='composite':
                    cap=D(values.get('environment',['50'])[0])
                    try:
                        p=number(entry.get('percent'))
                        if not 0<p<=cap:raise ValueError()
                        if p<cap and (not str(entry.get('adjustment_reason') or '').strip() or len(str(entry['adjustment_reason']))>1000):
                            add(phase,i,'adjustment_reason',f'{cap}% 미만 조정률을 결정한 근거를 입력하세요.')
                    except ValueError:add(phase,i,'percent',f'0% 초과 {cap}% 이하의 검토한 적용률을 입력하세요.')
                    if not str(entry.get('scope') or '').strip() or len(str(entry['scope']))>1000:add(phase,i,'scope','할증을 적용할 작업 범위를 1000자 이내로 입력하세요.')
                    if entry.get('composite_reviewed') is not True:add(phase,i,'composite_reviewed','실제 조건을 종합 검토했는지 확인하세요.')
            effect='time_loss' if kind in ('security','time') or kind=='environment' and (
                entry.get('mode')=='time' or entry.get('condition_reviews') is not None and entry.get('time_loss') is True
            ) else kind
            if kind=='environment' and entry.get('condition_reviews') is not None and entry.get('mode')=='composite':
                if not isinstance(entry.get('time_loss'),bool):
                    add(phase,i,'time_loss','출입·작업시간 제한과 같은 작업시간 손실을 반영하는지 확인하세요.')
            if effect in effects:add(phase,None,'entries','동일 성격의 출입통제·작업시간·환경 시간손실을 중복 가산할 수 없습니다.')
            effects.add(effect)
            if kind=='environment' and isinstance(entry.get('conditions'),list) and '위험' in entry['conditions'] and any(isinstance(e,dict) and e.get('kind')=='height' and e.get('applies')=='yes' for e in config['entries']):
                add(phase,i,'conditions','고소작업과 작업환경 위험의 중복을 해소할 때까지 계산을 보류합니다.')
        if len(effects)>1 and config.get('independent') is not True:
            add(phase,None,'independent','서로 다른 원인이며 같은 영향을 두 번 적용하지 않았는지 확인하세요.')
    return issues


def evaluate_phase(config, code, pages=PAGES, values=None):
    issues=review_issues({'install':config},code,values=values)
    if issues:
        raise ValueError(' / '.join(dict.fromkeys(x['message'] for x in issues)))
    if not isinstance(config, dict) or not isinstance(config.get('entries'), list):
        raise ValueError('일반 할증 조건 형식이 잘못되었습니다.')
    if config.get('guided') is True:
        if config.get('others_none') is not True:
            raise ValueError('선택한 조건 외에는 해당 사항이 없는지 확인하세요.')
        if config.get('scope_mode') == 'shared' and config.get('scope_confirmed') is not True:
            raise ValueError('공통 조건이 설치와 해체에 각각 적용되는지 확인하세요.')
        if config.get('source_review') is True and config.get('source_confirmed') is not True:
            raise ValueError('원문 적용 범위와 개별 품셈 주석의 중복 여부를 확인하세요.')
    if config.get('confirmed') is not True or not isinstance(config.get('reviewer'), str) or not config['reviewer'].strip():
        raise ValueError('품목별 적용 여부·원문·개별 주석과의 중복을 확인하고 검토자를 입력하세요.')
    if len(config['reviewer']) > 100 or len(config['entries']) > len(LABELS):
        raise ValueError('일반 할증 입력 길이 제한을 넘었습니다.')
    values=values or {}
    heights={m:values.get(m, rates) for m,rates in HEIGHT.items()}
    times=[(D(limit),rate) for limit,rate in zip(values.get('time_bounds',[t for t,_ in TIME]),values.get('time',[p for _,p in TIME]),strict=True)]
    entries, seen, effects, total = [], set(), set(), D(0)
    for entry in config['entries']:
        if not isinstance(entry, dict) or entry.get('kind') not in LABELS:
            raise ValueError('지원하지 않는 일반 할증 항목입니다.')
        kind = entry['kind']
        if kind in seen:
            raise ValueError('동일 성격 할증 중복: ' + LABELS[kind])
        seen.add(kind)
        if entry.get('applies') not in ('yes', 'no'):
            raise ValueError(LABELS[kind] + ': 해당/미해당을 확인하세요. 미확인은 0이 아닙니다.')
        if len(str(entry.get('reason') or '')) > 1000:
            raise ValueError(LABELS[kind] + ': 판단 근거는 1000자 이내로 입력하세요.')
        structured = kind == 'environment' and entry.get('structured') is True and entry['applies'] == 'yes'
        if structured:
            issues = structured_environment(entry, values)
            if issues:
                raise ValueError(' / '.join(message for _, message in issues))
            description = ' · '.join((' / '.join(entry['conditions']), ' / '.join(impact_choices(entry['impact'])), EXTENTS[entry['extent']]))
            reason = (entry.get('reason') or '').strip() if isinstance(entry.get('reason'), str) else ''
            entry = {**entry, 'reason': description + (' · ' + reason if reason else ''), 'scope': EXTENTS[entry['extent']]}
            if entry['extent'] == 'part_adjusted':
                entry['adjustment_reason'] = '감독자가 확인한 단계 전체 조정률 · ' + description
        if entry['applies'] == 'yes' and (not isinstance(entry.get('reason'), str) or not entry['reason'].strip()):
            raise ValueError(LABELS[kind] + ': 실제 조건과 판단 근거를 입력하세요.')
        if entry['applies'] == 'no':
            if kind == 'environment' and entry.get('structured') is True:
                impacts = impact_choices(entry.get('impact'))
                if impacts and valid_list(impacts, IMPACTS):
                    reason = str(entry.get('reason') or '')
                    entry = {**entry, 'reason': ' · '.join(filter(None, (' / '.join(impacts), reason)))}
            entries.append({**entry, 'percent': '0', 'source': f'공통 {CODES[kind]} PDF {pages[kind]}쪽'})
            continue
        effect = kind
        if kind == 'security':
            if entry.get('actual_restriction') is not True:
                raise ValueError('통제보안지역: 출입·작업 통제로 실질 작업시간이 줄어드는 경우만 적용합니다.')
            percent, effect = D(values.get('security',['20'])[0]), 'time_loss'
        elif kind == 'height':
            if code in SCAFFOLD_STANDARDS:
                raise ValueError('비계 자체 설치·해체 높이를 기설치 비계 위 고소작업으로 적용할 수 없습니다.')
            if entry.get('working_position_confirmed') is not True:
                raise ValueError('기설치 비계 위/고소작업차 탑승 작업과 실제 작업 높이 기준을 확인하세요.')
            percent = height_percent(entry.get('method'), entry.get('height_m'),heights,values)
        elif kind == 'time':
            if entry.get('qualifying_restriction') is not True or entry.get('excludes_preparation_wait') is not True:
                raise ValueError('단수·단전 등 원문상 제한 사유와 준비·대기를 뺀 실제 작업점유 가능시간을 확인하세요.')
            percent, effect = time_percent(entry.get('hours'),times), 'time_loss'
        elif kind == 'special':
            if entry.get('important_equipment') is not True:
                raise ValueError('중요기기 분해·가공·조립/특수시방·공법과 특별 기술·안전관리 조건을 확인하세요.')
            percent = number(entry.get('percent'))
            lower,upper=map(D,values.get('special',['5','10']))
            if not lower <= percent <= upper:
                raise ValueError(f'특수작업은 근거를 갖춘 사용자 선택 {lower}~{upper}%만 지원합니다.')
        else:
            selected = entry.get('conditions')
            if not isinstance(selected, list) or not selected or len(set(selected)) != len(selected) or any(x not in ENV for x in selected):
                raise ValueError('기타 작업환경의 실제 조건을 중복 없이 선택하세요.')
            if entry.get('reduced_ability') is not True:
                raise ValueError('기타 작업환경으로 작업능력이 저하되는 조건을 확인하세요.')
            if entry.get('mode') == 'time':
                if entry.get('excludes_preparation_wait') is not True:
                    raise ValueError('환경에 따른 시간 제한도 준비·대기를 제외한 시간을 확인하세요.')
                percent, effect = time_percent(entry.get('hours'),times), 'time_loss'
            elif entry.get('mode') == 'composite':
                if not structured and entry.get('composite_reviewed') is not True:
                    raise ValueError('기타 작업환경의 종합 판단 확인란을 확인하세요.')
                # One shared 50% cell; 1-4-1 ⑤ allows less when only part of the work is affected. No default.
                percent = number(entry.get('percent'))
                cap=D(values.get('environment',['50'])[0])
                if not D(0) < percent <= cap:
                    raise ValueError(f'기타 작업환경 종합 할증은 0% 초과, 원문 표의 {cap}% 이하로 입력하세요.')
                if structured and entry['extent']=='part_adjusted' and percent == cap:
                    raise ValueError(f'일부 영향의 단계 전체 조정률은 {cap}% 미만으로 검토하거나 영향 구간을 별도 품으로 나누세요.')
                if not str(entry.get('scope') or '').strip() or len(str(entry['scope'])) > 1000:
                    raise ValueError('기타 작업환경: 할증을 적용하는 작업 범위를 입력하세요(1-4-1 ⑤).')
                if percent < cap and (not str(entry.get('adjustment_reason') or '').strip() or len(str(entry['adjustment_reason'])) > 1000):
                    raise ValueError(f'기타 작업환경: {cap}% 미만으로 조정한 사유를 입력하세요(1-4-1 ⑤, 일부 작업에 영향).')
                if entry.get('time_loss') is True and entry.get('condition_reviews') is not None:
                    effect = 'time_loss'
            else:
                raise ValueError('기타 작업환경의 산정 방식을 선택하세요.')
            if '위험' in selected and any(e.get('kind') == 'height' and e.get('applies') == 'yes' for e in config['entries']):
                raise ValueError('고소 위험과 작업환경 위험의 동일 성격 중복 여부가 불명확하여 보류합니다.')
        if effect in effects:
            raise ValueError('동일 성격 할증 중복: 출입통제·작업시간·환경 시간손실은 함께 가산할 수 없습니다.')
        effects.add(effect)
        entries.append({**entry, 'percent': str(percent), 'effect': effect,
                        'source': f'공통 {CODES[kind]} PDF {pages[kind]}쪽'})
        total += percent
    if len(effects) > 1 and config.get('independent') is not True:
        raise ValueError('복수 할증의 독립된 원인과 동일 성격 중복 없음을 확인하세요.')
    return total, entries


def apply(out, answers, policy=None):
    """Apply an approved version's evidence pages and reviewed rates for existing conditions."""
    configs = answers.get('general_conditions')
    if not out['resources']:
        return out
    if configs is None:
        if answers.get('special') != ['해당 없음']:
            out['blockers'].append('특수조건이 선택됨: 실제 작업 단계별 할증 판단과 근거를 검토하세요.')
            out['resources'] = []
            out['status'] = 'review_required'
        return out
    try:
        if out['document_hash'] != SOURCE and not (isinstance(policy, dict) and policy.get('kind') == 'general'
                                                   and policy.get('document_hash') == out['document_hash'] and policy.get('basis_hash') == SOURCE):
            raise ValueError('일반 할증은 확인한 2026 정오표 1차 원문 버전 또는 승인된 버전별 정책에만 적용합니다.')
        page = (lambda p: int(policy['page_map'][str(p)])) if out['document_hash'] != SOURCE else (lambda p: p)
        pages = {k: page(v) for k, v in PAGES.items()}
        phases = {r['phase'] for r in out['resources']}
        issues=review_issues(configs,out.get('code'),phases,(policy or {}).get('values'),special=answers.get('special') or [])
        if isinstance(configs,dict):
            rate_review = {}
            for phase, config in configs.items():
                if not isinstance(config,dict) or not isinstance(config.get('entries'),list):
                    continue
                rates = []
                for i, entry in enumerate(config['entries']):
                    if any(x['phase']==phase and (x['index']==i or x['field']=='site_facts') and x['field'] in ('site_facts','conditions','exclusion_reason','applies') for x in issues):
                        continue
                    flags = {'confirmed':True,'reviewer':'검토 전','others_none':True,'scope_confirmed':True,'source_confirmed':True}
                    check = {**config, **flags, 'entries':[entry]}
                    try:
                        rate,rules = evaluate_phase(check,out.get('code'),pages,(policy or {}).get('values'))
                        rates.append({'index':i,'percent':str(rate),'source':rules[0]['source']})
                    except (KeyError,TypeError,ValueError):
                        continue
                rate_review[phase] = rates
            out['general_rate_review'] = rate_review
        if issues:
            out['general_issues']=issues
            raise ValueError(' / '.join(dict.fromkeys(x['message'] for x in issues)))
        resolved, failures = {}, []
        for ph, config in configs.items():
            try:
                resolved[ph] = evaluate_phase(config, out.get('code'), pages, (policy or {}).get('values'))
            except ValueError as ex:
                label = {'install': '설치', 'remove': '해체', 'install_remove': '설치·해체'}[ph]
                failures.append(f'{label} · {ex}')
        if failures:
            out['blockers'].extend('일반 할증 검토 필요: '+msg for msg in failures)
            out['resources']=[]
            out['status']='review_required'
            return out
        # 1-4-1 ③ names labor AND construction machinery; machinery is not surcharged automatically here.
        if any(r['kind'] != 'labor' and resolved.get(r['phase'], (0,))[0] for r in out['resources']):
            raise ValueError('건설기계 품의 일반 할증(1-4-1 ③ 인력 및 건설기계) 적용 여부는 별도 검토가 필요합니다. 장비 공량에는 자동 적용하지 않습니다.')
        out['general_conditions'] = {'version': VERSION, 'document_hash': out['document_hash'], 'formula': 'W = 기본품 × (1 + Σ 일반 할증)',
                                     **({'policy_basis': SOURCE, 'policy': policy['basis']} if out['document_hash'] != SOURCE else {}),
                                     'basis': f'1-4-1/2 PDF {page(79)}~{page(80)}쪽: 개별 주석 보정 후의 기본품, 동일 성격 중복 금지',
                                     'phases': {ph: {'percent': str(p), 'entries': es, 'reviewer': configs[ph]['reviewer'],
                                                     'site_facts': [f for f in answers['special'] if f in SPECIAL_MAP]
                                                     if configs[ph].get('scope_mode')=='shared' or 'site_facts' not in configs[ph] else configs[ph]['site_facts'],
                                                     **({'scope_mode': configs[ph]['scope_mode']} if configs[ph].get('guided') else {})}
                                                for ph, (p, es) in resolved.items()}}
        with localcontext() as ctx:
            ctx.prec = 40
            for r in out['resources']:
                if r['kind'] != 'labor':
                    continue
                percent, entries = resolved[r['phase']]
                r['before_general_factor'], r['before_general_amount'] = r['factor'], r['amount']
                r['general_percent'] = str(percent)
                r['factor'] = format(number(r['factor']) * (1 + percent / 100), 'f')
                r['amount'] = format(number(r['amount']) * (1 + percent / 100), 'f')
                r['derivation'] = (r.get('derivation', '') + f' | 일반 할증: 기본품 {r["before_general_factor"]} × (1 + {percent}/100)'
                                   f' (할증 전 공량 {r["before_general_amount"]}), 공통 1-4-2 PDF{page(80)}').strip(' |')
        out['source_pdf_pages'] = sorted(set(out['source_pdf_pages']) | {page(79), page(80)} |
                                         {pages[e['kind']] for _, es in resolved.values() for e in es})
    except (ValueError, TypeError, KeyError) as ex:
        out['blockers'].append('일반 할증 검토 필요: ' + str(ex))
        out['resources'] = []
        out['status'] = 'review_required'
    return out
