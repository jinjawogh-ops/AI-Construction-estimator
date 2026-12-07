"""Opt-in total cost review. Direct costs and historical snapshots retain their original scope."""
from bisect import bisect_right
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP

NOTICE = 'https://www.pps.go.kr/kor/bbs/view.do?bbsSn=2604070010&key=00038'
VAT_SOURCE = 'https://www.law.go.kr/법령/부가가치세법/제30조'
ESTIMATE_SOURCE = 'https://www.law.go.kr/LSW/admRulInfoP.do?admRulSeq=2100000273982'
SAFETY_SOURCE = 'https://www.moel.go.kr/info/lawinfo/instruction/view.do?bbs_seq=20250200610'
SAFETY_GUIDE = 'https://moel.go.kr/policy/policydata/view.do?bbs_seq=20250700128'
EMPLOYMENT_SOURCE = 'https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1027162135'
SITE_SAFETY_SOURCE = 'https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=286885'
VAT_POLICY = 'fixed-tax-v1'
LEGACY_EXCEL_DISPLAY_POLICY = 'reviewed-display-v1'
EXCEL_DISPLAY_POLICY = 'reviewed-display-v2'
STANDARD_VAT_RATE = 10
VERSION = '조달청 2026-04-13'
SOURCE_HASHES = {
    'building': '73cbb29069a7a1f630c36bc8ab2a7f4460e2620fbab707df73f589b4401a71a0',
    'civil': '38b92fc3a8ee3966857abf48a5a042058a166f4ecbc0f3eb29fdc448cd6008c6',
}
TRADES = {'building': '건축', 'civil': '토목', 'landscape': '조경'}
CONTRACT_TYPES = {'general':'종합공사', 'specialist':'전문공사', 'other':'전기·정보통신·소방·기타공사'}
PPS_FIXED_ROWS = ('admin','profit')
DIRECT_BREAKS = (10**9, 5*10**9, 30*10**9, 100*10**9)
DURATION_BREAKS = (184, 366, 1096)
# The AU estimate bands are grouped by each rate column's merge. Profit has one column for all contract types.
GENERAL_ADMIN_BANDS = ((0,'8',15),(5_000_000_000,'6.5',31),(30_000_000_000,'5.0',39),(100_000_000_000,'4.5',43))
OTHER_ADMIN_BANDS = ((0,'8',15),(500_000_000,'6.5',21),(3_000_000_000,'5',27),(10_000_000_000,'4.5',35))
PROFIT_BANDS = ((0,'15',15),(5_000_000_000,'12',31),(30_000_000_000,'10',39),(100_000_000_000,'9',43))
# Published cells AC/AL in rows 15–53; civil landscape uses AF/AO.
RATES = {
    'building': (
        ('17.5','17.9','18.2','19.4','17.4','17.8','18.1','19.2','17.5','17.9','18.2','19.4','17.5','17.9','18.2','19.4','17.4','17.8','18.1','19.3'),
        ('5','5.2','5.5','6.1','5.2','5.4','5.7','6.4','5.9','6','6.4','7','6.1','6.3','6.6','7.2','6.4','6.5','6.9','7.5')),
    'civil': (
        ('19.1','19.5','19.8','21','18.9','19.3','19.6','20.8','19','19.4','19.7','20.9','19.1','19.5','19.8','21','18.9','19.3','19.6','20.8'),
        ('5.5','5.7','6.1','6.7','5.8','5.9','6.3','6.9','6.4','6.6','6.9','7.6','6.6','6.8','7.2','7.8','6.9','7.1','7.4','8.1')),
    'landscape': (
        ('18.4','18.8','19.1','20.3','18.3','18.7','19','20.2','18.4','18.8','19.1','20.3','18.4','18.8','19.1','20.3','18.3','18.7','19','20.2'),
        ('4.9','5.1','5.4','6','5.1','5.3','5.6','6.3','5.8','5.9','6.3','6.9','6','6.1','6.5','7.1','6.2','6.4','6.8','7.4')),
}
LABELS = {
    'labor_overhead':'간접노무비', 'other':'기타경비', 'industrial':'산재보험료', 'employment':'고용보험료',
    'health':'건강보험료', 'care':'노인장기요양보험료', 'pension':'연금보험료', 'retirement':'퇴직공제부금비',
    'safety':'산업안전보건관리비', 'environment':'환경보전비', 'rental_guarantee':'건설기계 대여대금 지급보증서 발급금액',
    'subcontract_guarantee':'하도급대금 지급보증서 발급수수료', 'performance_guarantee':'공사이행보증수수료',
    'asbestos':'석면피해구제분담금', 'wage_claim':'임금채권부담금', 'site_safety':'안전관리비', 'quality':'품질관리비',
    'additional':'그 밖의 간접경비', 'admin':'일반관리비', 'profit':'이윤', 'damage':'공사손해보험료', 'vat':'부가가치세',
}
REVIEW_FACTS = {
    'employment': ('contract', '누가 시공하고 어떤 고용보험 적용 근거가 있나요?', '계약 상대의 업종·등록증, 보험 적용 검토서와 조달청 공사배정 등급을 확인하세요. 추정금액과 총공사금액(VAT 제외)은 구분합니다.'),
    'safety': ('contract', '이 공사는 산업안전보건관리비 계상 대상인가요?', '고용노동부 고시 제2025-11호 제2~4조와 별표 1·5를 대조하세요. 총공사금액, 공사 종류, 도급자 설치 관급재료와 완제품 가액을 확인합니다.'),
    'environment': ('contract', '환경보전비 기준표에서 어떤 공사 종류에 해당하나요?', '입찰공고와 환경관리계획에서 실제 공사의 종류, 적용 제외 근거와 직접공사비 계상 여부를 확인하세요.'),
    'rental_guarantee': ('contract', '건설기계를 대여하며 지급보증 발급 비용이 필요한가요?', '장비 임대 계획, 공사 업종 등록증, 건설기계대여대금 지급보증서 발급기준과 계약 특수조건을 확인하세요.'),
    'subcontract_guarantee': ('contract', '하도급 계획과 지급보증서 발급 조건이 확인됐나요?', '계약상 공사 구분, 하도급 내역 및 입찰공고의 보증·면제 조항을 확인하세요.'),
    'performance_guarantee': ('department', '계약에서 공사이행보증서를 요구하나요?', '입찰공고의 보증 방식, 계약법 적용 구분 및 공사기간을 계약 담당자와 확인하세요.'),
    'site_safety': ('quote', '안전관리계획·안전점검에 별도 비용이 있나요?', '안전관리계획서와 점검 견적을 확인하고, 내역에 계상한 안전시설 및 산업안전보건관리비와 범위를 대조하세요.'),
    'quality': ('quote', '별도 품질시험·검사 비용이 있나요?', '품질시험계획서, 시험 항목과 횟수, 시험기관의 견적을 확인하세요. 직접경비에 포함한 검사는 중복 계상하지 않습니다.'),
    'additional': ('quote', '별도로 계상해야 할 그 밖의 간접경비가 있나요?', '계약 특기시방서의 별도 의무와 견적을 확인하고 기존 직접경비 및 기타경비와 대조하세요.'),
    'damage': ('quote', '입찰공고에서 공사손해보험 가입을 요구하나요?', '보험 가입 조항, 담보 범위, 공기와 보험료 견적을 확인하세요.'),
}
ENV_CLASSES = {
    'road':('도로','0.9',68,68), 'plant':('플랜트','0.4',70,70), 'subway':('지하철','0.5',72,72),
    'rail':('철도','1.5',74,74), 'water':('상하수도','0.5',76,76), 'port_barrier':('항만 · 방지막 설치','1.8',78,80),
    'port':('항만 · 방지막 미설치','0.8',80,78), 'dam':('댐','1.1',82,82), 'development':('택지개발','0.6',84,84),
    'other_civil':('기타 토목','0.8',86,86), 'rebuild':('주택 재개발·재건축','0.7',88,90),
    'housing':('주택 신축','0.3',90,92), 'nonhousing':('그 밖의 건축','0.5',92,94),
    'landscape':('조경','0.3',94,88), 'specialist':('전문·개보수 기타 · 건축표','0.3',94,None),
}
SAFETY_CLASSES = {'building':'건축공사','civil':'토목공사','heavy':'중건설공사','special':'특수건설공사'}
RENTAL_CLASSES = {'building':('건축 종합건설업','0.07','CH19',None),
                  'industrial':('산업·설비 종합건설업','0.16','CH25','CI23'),
                  'civil':('토목 종합건설업','0.4',None,'CI19'),
                  'landscape':('조경 종합건설업','0.18',None,'CI27')}
SAFETY_BANDS = {
    'building':(('3.11',0),('2.28',4325000),('2.37',0),('2.64',0)),
    'civil':(('3.15',0),('2.53',3300000),('2.60',0),('2.73',0)),
    'heavy':(('3.64',0),('3.05',2975000),('3.11',0),('3.39',0)),
    'special':(('2.07',0),('1.59',2450000),('1.64',0),('1.78',0)),
}


def integer(value, maximum=10**13):
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 < number <= maximum and number == number.to_integral_value():
            return int(number)
    except (InvalidOperation, ValueError):
        pass
    return None


def rate(value):
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 < number <= 100 and number.as_tuple().exponent >= -6:
            return number
    except (InvalidOperation, ValueError):
        pass
    return None


def review_text(value):
    return value.strip()[:500] if isinstance(value,str) else ''


def money_input(value):
    return 0 if str(value).strip() == '0' else integer(value)


def vat_issue(net, vat, category, taxable, basis, label):
    if category not in ('taxable','exempt','mixed'):
        return f'{label}의 과세 구분을 선택하세요.'
    if category!='taxable' and not review_text(basis):
        return f'{label}의 면세·비과세 또는 혼합 과세 근거 문서를 입력하세요.'
    taxable_net=net if category=='taxable' else 0 if category=='exempt' else integer(taxable)
    if taxable_net is None or category=='mixed' and taxable_net>=net:
        return f'{label}에서 실제 과세되는 공급가액을 전체 공급가액보다 작게 입력하세요.'
    expected=Decimal(taxable_net)*STANDARD_VAT_RATE/100
    valid={int(expected.to_integral_value(rounding=rounding)) for rounding in (ROUND_DOWN,ROUND_HALF_UP)}
    if vat not in valid:
        amounts=' 또는 '.join(f'{n:,}원' for n in sorted(valid))
        return f'{label} VAT {vat:,}원이 확인된 과세 범위의 {amounts}과 다릅니다. 공급가액·과세 구분·VAT를 대조하세요.'
    return ''


def estimate_issue(facts, price, estimated):
    vat=money_input(facts.get('estimate_vat'))
    furnished=money_input(facts.get('estimate_furnished'))
    if price is None or estimated is None or vat is None or furnished is None:
        return '입찰공고의 추정가격·추정 VAT·도급자 설치 관급 예정액·추정금액을 확인하세요. 미확정은 빈칸으로 남겨 두세요.'
    issue=vat_issue(price,vat,facts.get('estimate_tax'),facts.get('estimate_taxable_net'),facts.get('estimate_tax_basis'),'입찰공고 추정가격')
    if issue:
        return issue
    expected=price+vat+furnished
    if expected!=estimated:
        return f'공고 추정금액 {estimated:,}원과 추정가격·VAT·관급 예정액 합계 {expected:,}원이 다릅니다. 같은 공고의 구성액과 기재 금액을 수정하세요.'
    return ''


def contract_amounts(facts, costs):
    """Reconcile the same contract once, keeping the VAT-inclusive and net bases separate."""
    net=integer(facts.get('contract_net'))
    vat=money_input(facts.get('contract_vat'))
    basis=review_text(facts.get('contract_amount_basis'))
    if net is None or vat is None or not basis or facts.get('contract_amount_confirmed') is not True:
        return None, '계약금액 구성에서 동일 공사 범위의 도급 공급가액·부가세와 문서 근거를 확인하세요.'
    issue=vat_issue(net,vat,facts.get('contract_tax'),facts.get('contract_taxable_net'),facts.get('contract_tax_basis'),'도급 계약')
    if issue:
        return None, issue
    direct=costs.get('direct_construction_total_krw')
    if direct is None:
        return None, '직접공사비를 확정한 뒤 계약금액 구성을 대조하세요.'
    if net<direct:
        return None, f'도급 공급가액 {net:,}원이 직접공사비 {direct:,}원보다 적습니다. 같은 공사 범위의 내역서와 계약 자료를 대조하세요.'
    lines=[r for r in costs.get('material_rows',[]) if r.get('supply')=='provided']
    if set(costs.get('provided_materials',[]))!={r['id'] for r in lines}:
        return None, '지급자재 가액을 명세와 연결하지 못했습니다. 자재 내역의 지급 품목·배분량·설치 주체를 확인하세요.'
    furnished=furnished_vat=0
    for line in lines:
        label=f"{line['name']} ({line['id']})"
        detail=line.get('contract_value') or {}
        installer=detail.get('installer')
        value=integer(detail.get('net'))
        tax=money_input(detail.get('vat'))
        if installer not in ('contractor','separate') or value is None or tax is None or not detail.get('basis'):
            return None, f'지급자재 {label}의 설치 주체, VAT 제외 지급 가액, 부가세 및 근거를 계약금액 구성에서 확인하세요.'
        issue=vat_issue(value,tax,detail.get('tax'),detail.get('taxable_net'),detail.get('tax_basis'),f'지급자재 {line["name"]}')
        if issue:
            return None, issue
        if installer=='separate':
            if not detail.get('separate_scope'):
                return None, f'지급자재 {line["name"]}의 별도 발주 계약과 현재 도급에서 제외한 설치 범위를 입력하세요.'
            if any(a.get('role')!='separate' for a in line.get('allocations',[])):
                return None, f'지급자재 {line["name"]}의 도급 설치 배분과 별도 발주 범위가 충돌합니다. 자재 역할과 설치 범위를 수정하세요.'
        if installer=='contractor':
            furnished+=value
            furnished_vat+=tax
    return {'net':net,'vat':vat,'basis':basis,'furnished':furnished,'furnished_vat':furnished_vat,
            'safety_total':net+vat+furnished+furnished_vat,'employment_total':net+furnished}, ''


def recorded_total_issue(facts, key, expected, label):
    entered=facts.get(key)
    if entered not in ('',None) and integer(entered)!=expected:
        shown=f'{integer(entered):,}원' if integer(entered) is not None else '형식 오류'
        return f'{label} 입력값({shown})과 계약금액 구성 합계 {expected:,}원이 다릅니다. 계약 범위, VAT와 지급 내역을 대조하고 입력액을 수정하세요.'
    return ''


def safety_applicability(facts, amounts, *, planned=False):
    total=None
    issue=''
    if facts.get('safety_scope')!='construction' or not review_text(facts.get('safety_basis')):
        issue='고시 제3조의 건설공사 범위와 근거 문서를 확인하세요.'
    elif facts.get('safety_contract_kind')=='lump_sum':
        total=amounts['safety_total']
        if not planned:
            issue=recorded_total_issue(facts,'safety_total',total,'산안비 총공사금액')
    elif facts.get('safety_contract_kind')=='unit':
        scope=facts.get('unit_scope')
        if scope not in ('whole','work'):
            issue='현재 설계가 단가계약 전체인지 개별 작업인지 확인하세요.'
        elif amounts['furnished']:
            issue='지급자재가 있는 단가계약은 총계약금액과 지급자재 범위를 담당자와 대조하세요. 자동 산정은 보류합니다.'
        elif planned or scope=='work':
            total=integer(facts.get('safety_total'))
            if (total is None or facts.get('unit_total_confirmed') is not True
                or not review_text(facts.get('unit_total_basis'))
                or facts.get('unit_total_kind') not in (('plan','contract') if planned else ('contract',))):
                issue='VAT를 포함한 단가계약 총계약금액과 같은 계약 범위의 계획·계약 문서 근거를 확인하세요.'
            elif not planned and total<amounts['safety_total']:
                issue='단가계약 총계약금액이 확인된 현재 작업의 총공사금액보다 적습니다. VAT와 계약 범위를 대조하세요.'
        else:
            total=amounts['safety_total']
            issue=recorded_total_issue(facts,'safety_total',total,'산안비 단가계약 총계약금액')
    else:
        issue='총액계약인지 단가계약인지 확인하세요.'
    return {'total_krw':total if not issue else None,'applies':None if issue else total>=20_000_000,'issue':issue}


def safety_review(facts, base, rounding, amounts, applicability):
    """PPS DJ7–62 and MOEL 2025-11 Arts. 2–4, Annex 1/5."""
    if applicability['issue'] or facts.get('safety_finished')!='none':
        return None
    reason=review_text(facts.get('safety_basis'))
    total=applicability['total_krw']
    label='단가계약 총계약금액' if facts.get('safety_contract_kind')=='unit' else '총공사금액'
    applicability_note=f'고시 제3조 · VAT 포함 {label} {total:,}원'
    if facts.get('safety_contract_kind')=='unit' and review_text(facts.get('unit_total_basis')):
        applicability_note+=' · '+review_text(facts['unit_total_basis'])
    if not applicability['applies']:
        return 0, f'{applicability_note} · 2천만 원 미만 · {reason}', None
    category=facts.get('safety_class')
    furnished_value=amounts['furnished']
    if (not isinstance(category,str) or category not in SAFETY_BANDS or facts.get('safety_no_overlap') is not True
        or base is None or base<=0 or rounding not in ('floor','half_up') or base>amounts['net']):
        return None
    def part(target):
        band=bisect_right((500_000_000,5_000_000_000),target)
        if band==2:
            health=facts.get('safety_health')
            if health not in ('required','not_required'):
                return None
            band+=health=='required'
        percent,fixed=SAFETY_BANDS[category][band]
        return Decimal(target)*Decimal(percent)/100+fixed,percent,fixed
    pure, full=part(base),part(base+furnished_value)
    if pure is None or full is None:
        return None
    amount=min(full[0],pure[0]*Decimal('1.2')) if furnished_value else pure[0]
    amount=int(amount.to_integral_value(rounding=ROUND_DOWN if rounding=='floor' else ROUND_HALF_UP))
    formula=f'{SAFETY_CLASSES[category]} · 재료비+직접노무비 {base:,}원 × {pure[1]}% + {pure[2]:,}원'
    if furnished_value:
        formula+=f' · 관급 {furnished_value:,}원 포함 {full[0]:,}원 ({full[1]}%, 기초액 {full[2]:,}원)과 미포함 × 1.2 ({pure[0]*Decimal("1.2"):,}원) 중 작은 값'
    return amount, f'{applicability_note} · 제2·4조 {formula} · {reason}', base


def price_rate(bands, price, column):
    index = bisect_right(bands, price, key=lambda band: band[0])-1
    lower, ratio, row = bands[index]
    upper = bands[index+1][0] if index+1<len(bands) else None
    return ratio, f'{VERSION} {column}{row} · 추정가격', [lower,upper]


def contract_stage_cost(costs, config, *, planned=False, provisional=False):
    if not isinstance(config,dict):
        raise ValueError('전체 공사비 설정 형식이 다릅니다.')
    mode = config.get('mode')
    if mode in (None,'','direct'):
        return None
    if mode not in ('pps','company'):
        raise ValueError('전체 공사비 적용 기준을 선택하세요.')
    is_pps = mode=='pps'
    # This function calculates a new result. Historical exports read stored rows directly.
    guided=is_pps
    facts=config.get('facts',{}) if guided else {}
    if not isinstance(facts,dict):raise ValueError('계약 및 현장조건 검토 형식이 다릅니다.')
    blockers, rows = [], []
    direct = costs['direct_construction_total_krw']
    values = {'material':costs['material_cost_krw'], 'direct_labor':costs['direct_labor_krw'], 'direct_expense':costs['direct_expense_krw']}
    rounding = config.get('rounding')
    if rounding not in ('floor','half_up'):
        blockers.append('원 단위 절사 또는 반올림 방침을 확인하세요.')
    reviewer = str(config.get('reviewer') or '').strip()[:100]
    standard = str(config.get('company_basis') or '').strip()[:500]
    if config.get('confirmed') is not True or not reviewer:
        blockers.append('감독자의 검토 확인과 이름이 필요합니다.')
    if not is_pps and not standard:
        blockers.append('회사 기준 문서명·버전·적용 근거를 입력하세요.')
    if direct is None:
        blockers.append('직접공사비를 먼저 확정하세요.')

    trade = config.get('trade')
    contract_type = config.get('contract_type')
    days = integer(config.get('days'), 20000)
    price = integer(config.get('estimated_price'))
    estimated = integer(config.get('estimated_amount'))
    notice_date = config.get('notice_date')
    verified_scope = False
    source_scope = False
    estimate_problem = ''
    if is_pps:
        try:
            day = date.fromisoformat(notice_date or '')
            valid_date = notice_date == day.isoformat() and date(2026,4,13) <= day <= date(2026,12,31)
        except (TypeError,ValueError):
            valid_date = False
        if not valid_date:
            blockers.append('이 요율표는 2026-04-13부터 검증한 2026년 입찰공고분에 적용합니다.')
        valid_trade = isinstance(trade,str) and trade in TRADES
        valid_contract = isinstance(contract_type,str) and contract_type in CONTRACT_TYPES
        if not valid_trade:
            blockers.append('조달청 기준에서 지원하는 건축·토목·조경 공종을 선택하세요.')
        if not valid_contract:
            blockers.append('입찰공고·계약 근거를 확인하고 계약상 공사 구분을 선택하세요.')
        if config.get('pps_scope_confirmed') is not True:
            blockers.append('조달청 적용 근거와 선택한 공종·공사 구분을 확인하세요.')
        if guided and not review_text(config.get('pps_basis')):
            blockers.append('입찰공고·내부 적용 기준에서 이 요율표를 선택한 문서와 항목을 입력하세요.')
        if days is None:
            blockers.append('공사기간을 1~20,000일의 정수로 입력하세요.')
        estimate_problem=estimate_issue(facts,price,estimated)
        if estimate_problem:
            blockers.append(estimate_problem)
        source_scope = valid_date and valid_trade and valid_contract and config.get('pps_scope_confirmed') is True and (not guided or bool(review_text(config.get('pps_basis'))))
        verified_scope = source_scope and bool(days) and not estimate_problem
    decisions = config.get('rows',{})
    if not isinstance(decisions,dict) or set(decisions)-set(LABELS):
        raise ValueError('전체 공사비 비목 검토 형식이 다릅니다.')
    work_only=guided and facts.get('safety_contract_kind')=='unit' and facts.get('unit_scope')=='work'
    work_scope_issue='단가계약 개별 작업의 금액·기간으로 계약 전체 제비율 구간을 판단할 수 없습니다. 계약 전체의 내역과 적용 기준을 확인하세요.'
    if work_only:
        blockers.append(work_scope_issue)
    if not planned and guided and facts.get('safety_contract_kind')=='unit' and facts.get('unit_total_kind')=='plan':
        blockers.append('단가계약의 계획 총액을 계약 확인값으로 사용할 수 없습니다. 계약 문서의 금액을 다시 대조하세요.')
    basis_names = {'material':'직접재료비','direct_labor':'직접노무비','direct_expense':'직접경비',
                   **LABELS}

    def add(key, basis=(), original=None, source='', excluded='', extra_round=None, automatic_reason='', computed=None, missing_basis='', condition_issue=''):
        decision = decisions.get(key,{})
        if not isinstance(decision,dict):
            raise ValueError(f'{LABELS[key]} 검토 형식이 다릅니다.')
        note = str(decision.get('reason') or '').strip()[:500]
        proposed = original
        kind = decision.get('kind','default')
        required_reason = kind in ('amount','exclude','rate')
        evidence=decision.get('plan_evidence')
        if work_only and key not in ('safety','indirect_material'):
            condition_issue=condition_issue or work_scope_issue
        selected = rate(decision.get('rate')) if kind=='rate' else rate(original)
        base = sum(values[k] for k in basis) if basis and all(values[k] is not None for k in basis) else None
        amount = None
        if not provisional and 'plan_evidence' in decision and evidence!='documented' and required_reason:
            condition_issue=condition_issue or '가정으로 입력한 비목입니다. 확인 문서와 해당 범위를 대조한 뒤 근거 상태를 다시 선택하세요.'
        manual_conflict=not condition_issue and guided and computed is None and not excluded and original is not None and kind!='default'
        if condition_issue:
            amount=None
        elif guided and computed is not None:
            amount,note,_=computed
            kind='amount' if amount else 'exclude'
        elif guided and excluded:
            amount,note,kind=0,excluded,'exclude'
        elif manual_conflict:
            blockers.append(f'{LABELS[key]}의 이전 수동 변경을 초기화하고 공식 요율을 적용하세요.')
        elif is_pps and key in PPS_FIXED_ROWS and kind!='default':
            blockers.append(f'조달청 {LABELS[key]}의 이전 수동 변경을 초기화하고 공식 요율을 적용하세요.')
        elif planned and required_reason and evidence not in (('documented','assumption') if provisional else ('documented',)):
            condition_issue='계획 문서로 확인한 입력은 근거 상태와 문서명·해당 항목을 입력하세요. 가정 입력은 잠정 검토에서만 검토합니다.'
        elif kind=='amount' and note and (not guided or decision.get('scope_reviewed') is True):
            amount = integer(decision.get('amount'))
        elif kind=='exclude' and note and (not guided or decision.get('scope_reviewed') is True):
            amount = 0
        elif kind=='default' and excluded:
            amount,note,kind = 0,excluded,'exclude'
        elif (kind=='default' or kind=='rate' and note and (not guided or decision.get('scope_reviewed') is True)) and selected is not None and base is not None and rounding in ('floor','half_up'):
            raw = Decimal(base)*selected/100
            if extra_round is not None:
                raw = raw.quantize(Decimal(1).scaleb(-extra_round),rounding=ROUND_HALF_UP)
            amount = int(raw.to_integral_value(rounding=ROUND_DOWN if rounding=='floor' else ROUND_HALF_UP))
            kind='rate'
        category,question,documents=REVIEW_FACTS.get(key,('basis','공사 조건과 공식 적용 기준을 확인하세요.','입찰공고, 계약서 및 기준표의 대상 구간을 확인하세요.'))
        pending=[basis_names[k] for k in basis if values[k] is None]
        status='excluded' if kind=='exclude' and amount==0 else 'automatic' if amount is not None and (kind=='rate' and not required_reason or computed) else 'reviewed' if amount is not None else category
        if amount is None:
            if condition_issue:
                status='contract'
                message=f'{LABELS[key]} · {condition_issue}'
            elif kind=='default' and selected is not None and pending:
                status='waiting'
                message=f'{LABELS[key]} · 기준 요율 {selected}% 확인. 선행 비용 산정 대기 ({", ".join(pending)}).'
            elif kind=='default' and missing_basis:
                status='source_hold'
                message=f'{LABELS[key]} · {missing_basis}'
            elif kind=='default' and selected is not None and rounding not in ('floor','half_up'):
                status='basis'
                message=f'{LABELS[key]} · 원 단위 처리 방침을 확인하세요.'
            elif kind=='rate' and selected is None:
                message=f'{LABELS[key]} · 요율은 0% 초과 100% 이하로 입력하세요. 소수점은 여섯 자리까지 지원합니다.'
            else:
                message=f'{LABELS[key]} · {question}' if kind=='default' else f'{LABELS[key]} · 적용 근거와 비목의 입력값을 확인하세요.'
            blockers.append(message)
        else:
            message=''
        row = {'key':key,'label':LABELS[key],'kind':kind,'basis':list(basis),'basis_label':' + '.join(basis_names[b] for b in basis),
               'base_krw':base,'original_rate':proposed,'rate':str(selected) if kind=='rate' and selected is not None else None,
               'amount_krw':amount,'source':source if source and is_pps else standard or '감독자 근거 확인',
               'reason':note or automatic_reason,'required_reason':required_reason or kind=='exclude' or bool(automatic_reason) or computed is not None,'extra_round':extra_round,
               'review_status':status,'question':question,'documents':documents,'issue':message,
               **({'plan_evidence':evidence} if required_reason and evidence in ('documented','assumption') else {}),
               **({'manual_conflict':True} if manual_conflict else {}),
               **({'fixed_base_krw':computed[2]} if computed is not None and computed[2] is not None else {})}
        rows.append(row)
        values[key]=amount

    labor=('direct_labor','labor_overhead')
    direct_basis=('material','direct_labor','direct_expense')
    material_basis=('material',)
    indirect=config.get('indirect_material') if not is_pps else None
    if indirect is not None and not isinstance(indirect,dict):
        raise ValueError('회사 간접재료비 검토 형식이 다릅니다.')
    if indirect and indirect.get('enabled') is True:
        basis = {'material': ('material',), 'direct': direct_basis}.get(indirect.get('basis')) if isinstance(indirect.get('basis'),str) else None
        selected = rate(indirect.get('rate'))
        reason = str(indirect.get('reason') or '').strip()[:500]
        confirmed = (indirect.get('no_overlap') is True and indirect.get('company_material_base') is True)
        base = sum(values[k] for k in basis) if basis and all(values[k] is not None for k in basis) else None
        amount = None
        if base is not None and base>0 and selected is not None and reason and confirmed and rounding in ('floor','half_up'):
            raw=Decimal(base)*selected/100
            amount=int(raw.to_integral_value(rounding=ROUND_DOWN if rounding=='floor' else ROUND_HALF_UP))
        if amount is None:
            blockers.append('간접재료비의 대상액·요율·회사 근거·직접재료비와의 중복 및 산정 기초를 확인하세요.')
        rows.append({'key':'indirect_material','label':'간접재료비','kind':'rate' if amount is not None else 'pending',
                     'basis':list(basis or ()),'basis_label':' + '.join(basis_names[k] for k in (basis or ())),
                     'base_krw':base,'original_rate':None,'rate':str(selected) if selected is not None else None,
                     'amount_krw':amount,'source':standard,'reason':reason,'required_reason':True,'extra_round':None})
        values['indirect_material']=amount
        material_basis+=('indirect_material',)
        basis_names['indirect_material']='간접재료비'
    cost_band=bisect_right(DIRECT_BREAKS,direct) if direct is not None else None
    admin=pft=None
    admin_source=VERSION+' 일반관리비(추정가격)'
    profit_source=VERSION+' 이윤(추정가격)'
    pps_policy={}
    if verified_scope or guided and source_scope:
        i=cost_band*4+bisect_right(DURATION_BREAKS,days) if cost_band is not None and days else None
        ref_row=15+2*i if i is not None else None
        column_l,column_o=('AF','AO') if trade=='landscape' else ('AC','AL')
        source_file='building' if trade=='building' else 'civil'
        column_general,column_other,column_profit=('BE','BK','BR') if source_file=='building' else ('BD','BL','BS')
        if price:
            bands,column=(GENERAL_ADMIN_BANDS,column_general) if contract_type=='general' else (OTHER_ADMIN_BANDS,column_other)
            admin,admin_source,admin_band=price_rate(bands,price,column)
            pft,profit_source,profit_band=price_rate(PROFIT_BANDS,price,column_profit)
            pps_policy={'contract_type':CONTRACT_TYPES[contract_type], 'admin_price_band':admin_band, 'profit_price_band':profit_band}
        add('labor_overhead',('direct_labor',),RATES[trade][0][i] if i is not None else None, f'{VERSION} {column_l}{ref_row}' if i is not None else VERSION)
        add('other',('material',*labor),RATES[trade][1][i] if i is not None else None, f'{VERSION} {column_o}{ref_row}' if i is not None else VERSION)
    else:
        source_file=None
        add('labor_overhead',('direct_labor',))
        add('other',(*material_basis,*labor))
    pps = lambda value: value if verified_scope or guided and source_scope else None
    add('industrial',labor,pps('3.56'),VERSION+' 산재보험료')
    amounts, amount_issue=contract_amounts(facts,costs) if guided else (None,'')
    if guided and amounts and config.get('tax') in ('taxable','exempt') and facts.get('contract_tax')!=config['tax'] and not review_text(facts.get('contract_tax_basis')):
        amounts=None
        amount_issue='도급 계약의 과세 구분과 현재 설계서 VAT 구분이 다릅니다. 서로 다른 과세 범위 또는 계약 세액 근거를 기록하세요.'
    employment_rate=employment_exclusion=employment_hold=''
    employment_source=VERSION+' 고용보험료'
    employment_basis=review_text(facts.get('employment_basis'))
    construction=facts.get('employment_contractor')
    employment_issue=amount_issue
    if guided and amounts:
        total=amounts['employment_total']
        if not planned:
            employment_issue=recorded_total_issue(facts,'employment_total',total,'고용보험 VAT 제외 총공사금액')
    if guided and not employment_issue and estimate_problem and construction=='registered':
        employment_issue='공고 추정금액의 구성을 확인한 뒤 고용보험 배정 구간을 검토하세요.'
    if guided and not employment_issue and (construction not in ('registered','unregistered') or not employment_basis):
        employment_issue='시공자 등록 여부와 해당 계약·보험 검토 문서를 확인하세요.'
    if guided and source_scope and not employment_issue:
        limits=(130,210,340,520,800,1200) if trade=='building' else (140,220,370,570,900,1400)
        band=bisect_right([b*100_000_000 for b in limits],estimated) if estimated else 0
        if construction=='unregistered' and total<20_000_000:
            employment_exclusion=f'원문 B85 · VAT 제외 총공사금액 {total:,}원 및 건설업자가 아닌 시공자 · {employment_basis}'
        elif construction=='registered' and band:
            employment_rate=('1.02','1.03','1.06','1.13','1.30','1.57')[band-1]
            employment_source+=f' AH{79-2*band}'
        elif construction=='registered' and estimated and not band:
            employment_hold='7등급 및 미만에는 이 화면에서 확정하는 요율이 없습니다. 고시금액·배정 기준과 계약 담당자의 적용 요율을 확인하세요.'
        employment_decision=decisions.get('employment',{})
        if not employment_exclusion and isinstance(employment_decision,dict) and employment_decision.get('kind')=='exclude':
            employment_issue='조달청 표의 미적용 조건을 충족하지 않습니다. 시공자 등록·공사금액과 적용 보험료를 계약 담당자에게 확인하세요.'
    add('employment',labor,employment_rate or None,employment_source,employment_exclusion,
         automatic_reason=employment_basis if employment_rate else '',missing_basis=employment_hold,condition_issue=employment_issue)
    known_days=days if verified_scope or guided and source_scope else None
    short='표의 30일 이상 기준 미충족' if known_days is not None and known_days<30 else ''
    add('health',('direct_labor',),pps('3.595') if known_days and not short else None,VERSION+' 건강보험료 AU51/53',short)
    add('care',('health',),pps('13.14') if known_days and not short else None,VERSION+' 장기요양보험료 BC51/55',short,4 if is_pps else None)
    add('pension',('direct_labor',),pps('4.75') if known_days and not short else None,VERSION+' 연금보험료 BQ51',short)
    known_estimated=estimated if guided and source_scope and not estimate_problem else None
    retirement='표의 추정금액 1억 원 이상 기준 미충족' if known_estimated and known_estimated<10**8 else ''
    add('retirement',('direct_labor',),pps('2.3') if known_estimated and not retirement else None,VERSION+' 퇴직공제부금비 AU110/113',retirement,
        condition_issue=estimate_problem if guided else '')
    safety_base=values['material']+values['direct_labor'] if values['material'] is not None and values['direct_labor'] is not None else None
    applicability=safety_applicability(facts,amounts,planned=planned) if guided and amounts else {'total_krw':None,'applies':None,'issue':amount_issue}
    safety_issue=applicability['issue']
    if guided and amounts and not safety_issue and facts.get('safety_finished') not in ('none','present'):
        safety_issue='완제품을 제작·납품하여 설치하는지 확인하세요.'
    if work_only and applicability['applies']:
        safety_issue='산안비 적용 대상입니다. 단가계약 전체의 계상 대상액과 작업별 배분 근거를 확인하세요. 작업 내역만으로 자동 계상하지 않습니다.'
    computed=safety_review(facts,safety_base,rounding,amounts,applicability) if guided and source_scope and not safety_issue else None
    safety_hold=''
    if guided and amounts and not safety_issue and computed is None:
        safety_decision=decisions.get('safety',{})
        if facts.get('safety_finished')=='present':
            safety_hold='완제품 가액·설치 범위와 포함/제외 비교를 담당자와 확인하고 별도 산정 근거를 입력하세요.'
        elif not isinstance(facts.get('safety_class'),str) or facts['safety_class'] not in SAFETY_CLASSES:
            safety_issue='고시 별표 5의 공사 분류를 확인하세요.'
        elif facts.get('safety_no_overlap') is not True:
            safety_issue='간접재료비의 별도 계상 여부와 안전 비용의 중복 여부를 먼저 확인하세요.'
        elif not safety_base:
            safety_issue='재료비와 직접노무비의 산안비 대상액을 확인하세요.'
        elif safety_base+amounts['furnished']>=5_000_000_000 and facts.get('safety_health') not in ('required','not_required'):
            safety_issue='대상액 50억 원 이상 구간의 보건관리자 선임 조건을 확인하세요.'
        if isinstance(safety_decision,dict) and safety_decision.get('kind') in ('exclude','rate'):
            safety_issue=safety_issue or '공식 자동 산정이 보류된 경우 담당자가 검토한 별도 산정 금액과 근거를 입력하세요.'
    add('safety',(*material_basis,'direct_labor'),source=SAFETY_SOURCE,computed=computed,
        missing_basis=safety_hold,condition_issue=safety_issue)
    env=facts.get('environment_class')
    env_basis=review_text(facts.get('environment_basis'))
    env_rate=env_excluded=''
    env_source=VERSION+' 환경보전비'
    env_issue=''
    if guided and (not isinstance(env,str) or env not in (*ENV_CLASSES,'electrical','telecom','fire','heritage','reviewed_other')):
        env_issue='공식 기준표에서 공사 종류를 확인하세요. 기준표 외의 별도 판단은 확인 문서와 계약 범위가 필요합니다.'
    elif guided and (not env_basis or facts.get('environment_separate') is not True):
        env_issue='공사 종류의 적용 근거와 직접경비에 이미 계상한 환경 비용을 대조하세요.'
    if guided and source_scope and not env_issue:
        if env in ('electrical','telecom','fire','heritage'):
            env_excluded=f'원문 AU101/104 적용 제외 공사 · {env_basis}'
        elif env in ENV_CLASSES:
            _,ratio,building_row,civil_row=ENV_CLASSES[env]
            cell=f'BT{building_row}' if trade=='building' else f'BU{civil_row}' if civil_row else ''
            if cell:
                env_rate=ratio;env_source+=' '+cell
            elif decisions.get('environment',{}).get('kind')=='exclude':
                env_issue='선택한 공사 종류를 0원으로 제외할 기준이 확인되지 않았습니다. 적용 기준을 담당자와 확인하세요.'
    add('environment',direct_basis,env_rate or None,env_source,env_excluded,automatic_reason=env_basis if env_rate else '',
        condition_issue=env_issue)
    rental_rate=rental_excluded=''
    rental_source=VERSION+' 건설기계 지급보증 종합·전문 업종 확인'
    rental=facts.get('rental_class')
    rental_basis=review_text(facts.get('rental_basis'))
    if guided and source_scope and rental_basis and isinstance(rental,str):
        if rental in ('electrical','telecom','fire','heritage'):
            rental_excluded=f'원문 BY41/BZ41 적용 제외 공사 · {rental_basis}'
        elif contract_type=='general' and rental in RENTAL_CLASSES and facts.get('rental_required') is True:
            _,ratio,building_cell,civil_cell=RENTAL_CLASSES[rental]
            cell=building_cell if trade=='building' else civil_cell
            if cell:
                rental_rate=ratio;rental_source=VERSION+' '+cell
    rental_issue=''
    if guided and facts.get('rental_required') is True and not (rental_rate or rental_excluded):
        if (not rental_basis or not isinstance(rental,str) or rental not in RENTAL_CLASSES
            or isinstance(decisions.get('rental_guarantee'),dict) and decisions['rental_guarantee'].get('kind')=='exclude'):
            rental_issue='장비 대여로 보증이 필요한 경우 실제 업종과 발급 근거를 확인하고 필요 금액을 산정하세요.'
    add('rental_guarantee',direct_basis,rental_rate or None,rental_source,rental_excluded,
        automatic_reason=rental_basis if rental_rate else '',condition_issue=rental_issue)
    sub_rate=sub_reason=''
    sub_source=VERSION+' 하도급 및 계약종류 확인'
    sub_basis=review_text(facts.get('subcontract_basis'))
    if guided and source_scope:
        if contract_type=='specialist':
            sub_reason='원문 BY86/BZ86 전문공사 적용 제외 · '+review_text(config.get('pps_basis'))
        elif contract_type=='general' and price and price<30_000_000_000 and facts.get('subcontract_required') is True and sub_basis:
            band=bisect_right((5_000_000_000,10_000_000_000),price)
            sub_rate=('0.081','0.08','0.075')[band]
            sub_source=VERSION+' '+('DB' if trade=='building' else 'DC')+str(68+3*band)
    sub_issue=''
    if guided and facts.get('subcontract_required') is True and not (sub_rate or sub_reason):
        if not sub_basis or isinstance(decisions.get('subcontract_guarantee'),dict) and decisions['subcontract_guarantee'].get('kind')=='exclude':
            sub_issue='하도급 보증이 필요한 경우 보증 근거를 확인하고 필요 금액을 산정하세요.'
    add('subcontract_guarantee',direct_basis,sub_rate or None,sub_source,sub_reason,
        automatic_reason=sub_basis if sub_rate else '',condition_issue=sub_issue)
    add('performance_guarantee',direct_basis,source=VERSION+' 계약 조건, 공사기간 및 적용 기준 확인')
    add('asbestos',labor,pps('0.006'),VERSION+' 법정부담금')
    add('wage_claim',labor,pps('0.09'),VERSION+' 법정부담금')
    add('site_safety',source=SITE_SAFETY_SOURCE)
    for key in ('quality','additional'):
        add(key, source='필요 비용과 직접경비 포함 여부를 확인')
    expenses = ('direct_expense',*(r['key'] for r in rows if r['key'] not in ('labor_overhead','indirect_material')))
    add('admin',(*material_basis,*labor,*expenses),admin,admin_source,missing_basis='추정가격이 확인되면 공식 구간을 선택합니다.' if is_pps and not price else '')
    add('profit',(*labor,*expenses,'admin'),pft,profit_source,missing_basis='추정가격이 확인되면 공식 구간을 선택합니다.' if is_pps and not price else '')
    add('damage',source='공사손해보험의 적용 근거 및 금액 확인')
    adjustment = config.get('adjustment') if not is_pps else None
    if adjustment is not None and not isinstance(adjustment,dict):
        raise ValueError('회사 단수조정 검토 형식이 다릅니다.')
    subtotal_before_adjustment = None
    if adjustment and adjustment.get('enabled') is True:
        pre_basis=(*direct_basis,*(r['key'] for r in rows))
        subtotal_before_adjustment = sum(values[k] for k in pre_basis) if all(values[k] is not None for k in pre_basis) else None
        reduction=integer(adjustment.get('reduction'))
        reason=str(adjustment.get('reason') or '').strip()[:500]
        amount=None
        if subtotal_before_adjustment is not None and reduction is not None and reduction<subtotal_before_adjustment and reason and adjustment.get('confirmed') is True:
            amount=-reduction
        if amount is None:
            blockers.append('단수조정 감액, 적용 근거 및 VAT 전 감액 확인이 필요합니다.')
        rows.append({'key':'adjustment','label':'단수조정','kind':'amount' if amount is not None else 'pending',
                     'basis':[],'basis_label':'VAT 전 공급가액 감액','base_krw':None,'original_rate':None,
                     'rate':None,'amount_krw':amount,'source':standard,'reason':reason,'required_reason':True,'extra_round':None})
        values['adjustment']=amount
        basis_names['adjustment']='단수조정'
    subtotal_basis=(*direct_basis,*(r['key'] for r in rows))
    subtotal=sum(values[k] for k in subtotal_basis) if all(values[k] is not None for k in subtotal_basis) else None
    tax=config.get('tax')
    tax_reason=config.get('tax_reason')
    tax_reason=tax_reason.strip() if isinstance(tax_reason,str) else ''
    vat_override=decisions.get('vat',{})
    vat_default=isinstance(vat_override,dict) and vat_override.get('kind','default')=='default'
    if not vat_default:
        blockers.append('이전 부가가치세 변경 기록을 초기화하고 과세 구분을 확인하세요.')
    if tax not in ('taxable','exempt'):
        blockers.append('부가가치세 과세 구분을 선택하세요.')
    elif tax=='exempt' and not tax_reason:
        blockers.append('면세·비과세 근거를 입력하세요.')
    vat=None
    vat_rate=str(STANDARD_VAT_RATE) if tax=='taxable' else None
    if vat_default and subtotal is not None:
        if tax=='taxable' and rounding in ('floor','half_up'):
            raw=Decimal(subtotal)*STANDARD_VAT_RATE/100
            vat=int(raw.to_integral_value(rounding=ROUND_DOWN if rounding=='floor' else ROUND_HALF_UP))
        elif tax=='exempt' and tax_reason:
            vat=0
    vat_kind='pending' if vat is None else 'rate' if tax=='taxable' else 'exclude'
    rows.append({'key':'vat','label':LABELS['vat'],'kind':vat_kind,'basis':list(subtotal_basis),
                 'basis_label':' + '.join(basis_names[k] for k in subtotal_basis),'base_krw':subtotal,
                 'original_rate':vat_rate,'rate':vat_rate if vat_kind=='rate' else None,'amount_krw':vat,
                 'source':VAT_SOURCE,'reason':tax_reason[:500] if tax=='exempt' else '',
                 'required_reason':tax=='exempt','extra_round':None,'review_status':'excluded' if vat==0 and tax=='exempt' else 'automatic' if vat is not None else 'waiting' if subtotal is None else 'basis',
                 'question':'부가가치세 구분과 근거를 확인하세요.','documents':'계약 담당자와 과세 구분 및 면세·비과세 근거를 확인하세요.','issue':'공급가액 산정 대기' if subtotal is None else ''})
    return {'mode':mode,'version':VERSION if is_pps else standard,'source':NOTICE if is_pps else standard,
            'attachment_sha256':SOURCE_HASHES.get(source_file),'trade':TRADES.get(trade,'') if isinstance(trade,str) else '',
            'notice_date':notice_date,'days':days,'estimated_price':price,'estimated_amount':estimated,'reviewer':reviewer,
            'rounding':rounding,'tax':tax,'vat_policy':VAT_POLICY,'excel_display_policy':EXCEL_DISPLAY_POLICY,
            'rows':rows,'blockers':blockers,'subtotal_krw':subtotal,**pps_policy,
            **({'workflow':'guided-v1','pps_basis':review_text(config.get('pps_basis')),'facts':facts,
                'contract_amounts':amounts,'contract_amount_issue':amount_issue,'estimate_issue':estimate_problem,
                'safety_applicability':applicability} if guided else {}),
            'direct_band':[0 if cost_band==0 else DIRECT_BREAKS[cost_band-1],None if cost_band==len(DIRECT_BREAKS) else DIRECT_BREAKS[cost_band]] if verified_scope and cost_band is not None else None,
            **({'subtotal_before_adjustment_krw':subtotal_before_adjustment} if 'adjustment' in values else {}),
            'vat_krw':vat,'total_krw':subtotal+vat if not blockers and vat is not None else None}


# ---------------------------------------------------------------------------------------------
# TASK-015W: business stages. 'contract' (default for every older draft) keeps the verified
# notice/contract path above untouched. 'design' and 'provisional' derive the amount bases from the
# design itself and never ask for a notice or contract that does not exist yet.
STAGES = {'design':'발주 전 설계', 'provisional':'잠정 검토', 'contract':'공고·계약정보 확인 후'}
DERIVATION = 'band-self-consistency-v1'
EMPLOYMENT_LIMITS = {'building':(130,210,340,520,800,1200), 'civil':(140,220,370,570,900,1400)}
ASSUMABLE_FACTS = {
    'employment_contractor':'employment_basis', 'employment_basis':None, 'safety_scope':'safety_basis', 'safety_basis':None,
    'safety_class':'safety_basis', 'safety_contract_kind':'safety_basis', 'safety_finished':'safety_basis',
    'safety_no_overlap':'safety_basis', 'safety_health':'safety_basis', 'environment_class':'environment_basis',
    'environment_basis':None, 'environment_separate':'environment_basis', 'rental_required':'rental_basis',
    'rental_class':'rental_basis', 'rental_basis':None, 'subcontract_required':'subcontract_basis', 'subcontract_basis':None,
}
DESIGN_DATE_PROBLEM = '설계기준일이 검증한 조달청 요율표 적용 기간(2026-04-13~2026-12-31) 밖입니다. 이 기간 밖의 공식 요율표 확인 전에는 확정 산정하지 않습니다.'
NOTICE_DATE_PROBLEM = '이 요율표는 2026-04-13부터 검증한 2026년 입찰공고분에 적용합니다.'


DESIGN_WORDS = (('입찰공고 추정가격','설계 공급가액'), ('도급 계약의 과세 구분을 선택하세요','설계 공급가액의 VAT 과세 구분을 선택하세요'),
                ('도급 계약','계획 계약'), ('계약금액 구성에서 동일 공사 범위의 도급 공급가액·부가세와 문서 근거를 확인하세요','VAT 과세 구분과 관급·지급자재 계획 가액을 확인하세요'),
                ('직접공사비를 확정한 뒤 계약금액 구성을 대조하세요','직접공사비를 먼저 확정하세요'),
                ('공고 추정금액의 구성을 확인한 뒤 고용보험 배정 구간을 검토하세요','설계 추정금액이 정해진 뒤 고용보험 배정 구간을 검토하세요'))


def design_words(text):
    for old, new in DESIGN_WORDS:
        text = text.replace(old, new)
    return text


def vat_of(net, tax, rounding):
    if tax!='taxable':
        return 0
    raw = Decimal(net)*STANDARD_VAT_RATE/100
    return int(raw.to_integral_value(rounding=ROUND_DOWN if rounding=='floor' else ROUND_HALF_UP))


def contractor_furnished(costs):
    """Planned contractor-installed furnished materials: (net, vat), or (None, None) when incomplete."""
    net=vat=0
    for line in costs.get('material_rows',[]):
        if line.get('supply')!='provided':
            continue
        detail=line.get('contract_value') or {}
        if detail.get('installer')!='contractor':
            continue
        value, tax = integer(detail.get('net')), money_input(detail.get('vat'))
        if value is None or tax is None:
            return None, None
        net+=value; vat+=tax
    return net, vat


def price_breakpoints(config, quantities):
    """Smallest design supply amount at which every official amount basis reaches each published limit."""
    contract_type, trade = config.get('contract_type'), config.get('trade')
    facts = config.get('facts') or {}
    limits=[]  # (quantity name, threshold)
    for bands in ((GENERAL_ADMIN_BANDS if contract_type=='general' else OTHER_ADMIN_BANDS), PROFIT_BANDS):
        limits += [('price',b[0]) for b in bands[1:]]
    if contract_type=='general' and facts.get('subcontract_required') is True:
        limits += [('price',b) for b in (5_000_000_000,10_000_000_000,30_000_000_000)]
    limits += [('estimate',x*10**8) for x in EMPLOYMENT_LIMITS['building' if trade=='building' else 'civil']]
    limits += [('estimate',10**8),('employment',20_000_000)]
    if facts.get('safety_contract_kind')!='unit':
        limits.append(('safety',20_000_000))
    points=set()
    for name, threshold in limits:
        low, high = 1, threshold
        while low<high:
            mid=(low+high)//2
            if quantities(mid)[name]>=threshold:
                high=mid
            else:
                low=mid+1
        points.add(low)
    return sorted(points)


def design_cost(costs, config, stage):
    from bisect import bisect_right as bisect
    provisional = stage=='provisional'
    facts = config.get('facts') or {}
    if not isinstance(facts,dict):
        raise ValueError('계약 및 현장조건 검토 형식이 다릅니다.')
    facts = dict(facts)
    notes, assumptions = [], []
    raw = config.get('assumptions') or {}
    if not isinstance(raw,dict) or set(raw)-set(ASSUMABLE_FACTS):
        raise ValueError('가정값 검토 형식이 다릅니다.')
    if any(value not in ('',None) for value in raw.values()) and not provisional:
        raise ValueError('가정값은 잠정 검토에서만 사용할 수 있습니다.')
    for key, reason in raw.items():
        text = review_text(reason)
        if not text and facts.get(key) in (None,''):
            continue   # left blank in the form: not an assumption
        if not text or facts.get(key) in (None,''):
            notes.append(f'가정값 {key}의 값과 가정 사유를 함께 입력하세요.')
            continue
        assumptions.append({'key':key,'value':facts[key],'reason':text})
        paired = ASSUMABLE_FACTS[key]
        if paired and not review_text(facts.get(paired)):
            facts[paired] = f'가정: {text}'
    rounding, tax = config.get('rounding'), config.get('tax')
    tax_reason = config.get('tax_reason').strip() if isinstance(config.get('tax_reason'),str) else ''
    design_date = costs.get('design_date')
    direct = costs['direct_construction_total_krw']
    furnished, furnished_vat = contractor_furnished(costs)
    if furnished is None:
        furnished = furnished_vat = 0   # contract_amounts() reports the incomplete furnished value itself

    is_unit=facts.get('safety_contract_kind')=='unit'
    if is_unit and direct is not None and integer(facts.get('safety_total')) is not None:
        minimum=direct+furnished+furnished_vat
        if tax=='taxable' and rounding in ('floor','half_up'):
            minimum+=vat_of(direct,tax,rounding)
        if integer(facts['safety_total'])<minimum:
            notes.append('단가계약 총계약금액이 현재 설계의 직접공사비와 해당 VAT·지급자재 합계보다 적습니다. 같은 계약 범위인지 확인하세요.')
            facts['unit_total_confirmed']=False

    def build(price, *, compare_automatic_employment=False):
        vat = vat_of(price,tax,rounding) if rounding in ('floor','half_up') else 0
        derived = {**facts, 'contract_net':str(price), 'contract_vat':str(vat), 'contract_tax':tax if tax in ('taxable','exempt') else None,
                   'contract_tax_basis':tax_reason, 'contract_amount_basis':'발주 전 설계 산정 후보 금액(실제 계약 아님)',
                   'contract_amount_confirmed':True, 'estimate_tax':tax if tax in ('taxable','exempt') else None,
                   'estimate_tax_basis':tax_reason, 'estimate_vat':vat, 'estimate_furnished':furnished}
        internal = {k:v for k,v in config.items() if k not in ('stage','assumptions','facts')}
        internal.update(mode='pps', facts=derived, notice_date=design_date, estimated_price=str(price),
                        estimated_amount=price+vat+furnished)
        if provisional:
            internal.update(confirmed=True, reviewer=review_text(config.get('reviewer')) or '잠정 검토(미확인)', pps_scope_confirmed=True)
            if not review_text(internal.get('pps_basis')):
                internal['pps_basis']='잠정 검토 · 가정 조건'
        if compare_automatic_employment:
            internal['rows']={**internal['rows'],'employment':{'kind':'default'}}
        return contract_stage_cost(costs, internal, planned=True, provisional=provisional)

    def quantities(price):
        vat = vat_of(price,tax,rounding) if rounding in ('floor','half_up') else 0
        return {'price':price,'estimate':price+vat+furnished,'safety':price+vat+furnished+furnished_vat,'employment':price+furnished}

    candidates, review, status, selected = [], None, 'incomplete', None
    if direct is None:
        review = build(1)
    else:
        points = [p for p in price_breakpoints({**config,'facts':facts},quantities) if p>direct]
        starts = [direct,*points]
        for index, start in enumerate(starts):
            result = build(start)
            subtotal = result['subtotal_krw']
            where = bisect(points,subtotal) if result['total_krw'] is not None else None
            conflict=False
            if any(r['key']=='employment' and r.get('manual_conflict') for r in result['rows']):
                # Check whether the published automatic rate could produce a result in this interval.
                automatic=build(start,compare_automatic_employment=True)
                conflict=automatic['total_krw'] is not None and bisect(points,automatic['subtotal_krw'])!=index
            outcome='consistent' if where==index else 'outside' if where is not None else 'inapplicable' if conflict else 'incomplete'
            candidates.append({'from':start,'to':starts[index+1] if index+1<len(starts) else None,'subtotal_krw':subtotal,
                               'vat_krw':result['vat_krw'],'consistent':where==index,'blockers':len(result['blockers']),
                               'conflict':conflict,'outcome':outcome,'_result':result})
        found = [c for c in candidates if c['consistent']]
        unresolved = [c for c in candidates if c['outcome']=='incomplete']
        if unresolved:
            # A band that cannot be calculated cannot be excluded either, so nothing is confirmed.
            status = 'incomplete'
            review = unresolved[0]['_result']
        elif len(found)==1:
            status = 'unique'
            selected = found[0]['subtotal_krw']
            review = build(selected)
            if review['total_krw'] is None or review['subtotal_krw']!=selected:
                status, selected = 'unstable', None
        elif len(found)>1:
            status = 'multiple'
        else:
            status = 'none'
        review = review or next((c['_result'] for c in candidates if c['subtotal_krw'] is not None), candidates[0]['_result'])
    blockers = [DESIGN_DATE_PROBLEM if b==NOTICE_DATE_PROBLEM else design_words(b) for b in review['blockers']]
    review = {**review,'rows':[{**r,'issue':design_words(r['issue'])} if r.get('issue') else r for r in review['rows']]}
    blockers += notes
    unit_comparison=None
    if status=='unique':
        if is_unit and facts.get('unit_scope')=='whole':
            planned_total=review['safety_applicability']['total_krw']
            design_total=review['contract_amounts']['safety_total']
            conflict=(planned_total>=20_000_000)!=(design_total>=20_000_000)
            unit_comparison={'planned_krw':planned_total,'design_krw':design_total,
                             'basis':review_text(facts.get('unit_total_basis')),'conflict':conflict}
            if conflict:
                issue=(f'VAT 포함 계획 총액 {planned_total:,}원과 설계 비교액 {design_total:,}원이 '
                       '2천만 원 기준의 서로 다른 구간에 있습니다. 전체 계약 범위, VAT와 포함 비목을 '
                       '계획 문서 및 설계내역서와 대조하고 적용 판단 근거를 다시 확인하세요. 잠정 검토로 남깁니다.')
                blockers.append(issue)
                review.update(subtotal_krw=None,vat_krw=None,safety_applicability={'total_krw':None,'applies':None,'issue':issue})
                for index,row in enumerate(review['rows']):
                    if row['key'] in ('safety','admin','profit','vat'):
                        review['rows'][index]={**row,'amount_krw':None,'review_status':'waiting','issue':issue,'reason':'', 'fixed_base_krw':None}
        if not (is_unit and facts.get('unit_scope')=='work'):
            keys=('employment_total',) if is_unit else ('safety_total','employment_total')
            for key in keys:
                issue=recorded_total_issue(facts,key,review['contract_amounts'][key],
                                           '고용보험 VAT 제외 금액' if key=='employment_total' else '산안비 총공사금액')
                if issue:
                    blockers.append(design_words(issue))
    else:
        plausible=[c['_result'] for c in candidates if c['outcome'] in ('consistent','incomplete')]
        plausible=plausible or [c['_result'] for c in candidates if c['outcome']=='outside']
        for index, row in enumerate(review['rows']):
            if len({r['rows'][index]['amount_krw'] for r in plausible})>1:
                review['rows'][index]={**row,'amount_krw':None,'review_status':'waiting',
                                       'issue':row['issue'] or '구간별로 금액이 달라 적용 구간 확인을 기다립니다.'}
        review.update(subtotal_krw=None, vat_krw=None)
        if not is_unit:
            review['safety_applicability']={'total_krw':None,'applies':None,
                                            'issue':'적용 판단 금액은 설계 공급가액의 구간 확인을 기다립니다.'}
    band_basis=review_text(config.get('band_basis'))
    band_reviewed=bool(band_basis) and config.get('band_confirmed') is True
    if not provisional and not band_reviewed:
        blockers.append('발주 전 검토 완료에는 공식 또는 회사 기준의 구간 산정 방법과 적용 문서 확인이 필요합니다. 근거가 미확인인 경우 잠정 검토를 사용하세요.')
    messages = {'incomplete':'일부 요율 구간 후보는 필요한 조건이 아직 확정되지 않아 비교할 수 없습니다. 위의 미확정 비목을 확인하세요.',
                'multiple':'설계 공급가액이 속할 수 있는 요율 구간이 둘 이상입니다. 공식 선택 기준이 없으므로 확정하지 않고 구간별 결과를 비교하세요.',
                'none':'설계 공급가액이 선택한 요율 구간과 일치하는 구간이 없습니다(경계값 근처). 확정하지 않고 구간별 결과를 비교하세요.',
                'unstable':'구간 재계산 결과가 일치하지 않아 확정하지 않습니다.'}
    if status in messages and direct is not None and not (status=='incomplete' and not candidates):
        blockers.append(messages[status])
    public = [{k:v for k,v in c.items() if k!='_result'} for c in candidates]
    review = {**review,'stage':stage,'stage_label':STAGES[stage],'blockers':blockers,
              'derivation':{'method':DERIVATION,'status':status,'selected_price_krw':selected,'candidates':public,
                            'furnished_krw':furnished,'furnished_vat_krw':furnished_vat,
                            'basis':band_basis,'basis_confirmed':band_reviewed,
                            'note':'프로그램이 설계 공급가액을 추정가격으로 가정해 조달청 요율 구간과 비교합니다. 구간 일치는 프로그램의 검산 결과입니다.'}}
    if blockers:
        review['total_krw'] = None
    if unit_comparison is not None:
        review['unit_total_comparison']=unit_comparison
    if provisional:
        known = [r for r in review['rows'] if r['amount_krw'] is not None]
        total = review['total_krw'] if not blockers else None
        totals = [c['_result']['total_krw'] for c in candidates if c['outcome']==('consistent' if status=='multiple' else 'outside')]
        spread = None
        if status in ('multiple','none'):
            spread = [min(totals),max(totals)] if totals else None
        review['total_krw'] = None
        review['provisional'] = {
            'status':'complete' if total is not None else 'range' if spread else 'partial',
            'total_krw':total, 'range_krw':spread, 'direct_krw':direct,
            'known_amount_krw':direct+sum(r['amount_krw'] for r in known if r['key']!='vat') if direct is not None else None,
            'unresolved':[{'key':r['key'],'label':r['label'],'reason':r['issue'] or r['question']} for r in review['rows'] if r['amount_krw'] is None],
            'assumptions':assumptions+[{'key':LABELS[key],'value':decision.get('amount') if decision.get('kind')=='amount' else decision.get('rate') if decision.get('kind')=='rate' else '적용 제외','reason':decision.get('reason','')}
                                      for key,decision in config.get('rows',{}).items() if decision.get('plan_evidence')=='assumption' and decision.get('kind','default')!='default'],
            'note':'가정값과 미확정 항목을 포함한 참고 계산입니다. 공식 확인·승인 결과가 아니며 승인 요청과 확정 Excel 출력은 차단됩니다.'}
    return review


def final_cost(costs, config):
    if not isinstance(config,dict):
        raise ValueError('전체 공사비 설정 형식이 다릅니다.')
    stage = config.get('stage')
    if stage not in (None,'') and (not isinstance(stage,str) or stage not in STAGES):
        raise ValueError('업무 단계를 선택하세요.')
    if stage in (None,'','contract'):
        review = contract_stage_cost(costs, config)
        if review is not None:
            if stage=='contract':
                review['stage'] = 'contract'
            raw=config.get('assumptions')
            if raw and (not isinstance(raw,dict) or any(value not in ('',None) for value in raw.values())):
                review['blockers'].append('잠정 가정 입력을 확인된 공고·계약 자료와 대조하고 가정 사유를 정리한 뒤 다시 검토하세요.')
                review['total_krw']=None
        return review
    if config.get('mode')!='pps':
        raise ValueError('발주 전 설계와 잠정 검토는 조달청 기준에서만 제공합니다.')
    return design_cost(costs, config, stage)
