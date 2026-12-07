"""Reviewed equipment inputs for common specification 8-1-5 through 8-1-7."""
from decimal import Decimal as D, ROUND_FLOOR


def hourly_rate(price, coefficient, exponent):
    places = max(0,-coefficient.normalize().as_tuple().exponent)
    denominator = places-exponent
    if denominator>30 or price>=D(2**53) or coefficient>=D(2**53):
        raise ValueError('취득가격 × 계수의 자릿수가 Excel 정수 계산 범위를 넘습니다. 자료를 확인하세요.')
    integer = int(coefficient * D(10)**places)
    numerator = int(price)*integer
    hourly = (price*coefficient*D(10)**exponent).to_integral_value(ROUND_FLOOR)
    if numerator>=2**53 or int(numerator/10**denominator)!=hourly:
        raise ValueError('취득가격 × 계수의 자릿수가 Excel 정수 계산 범위를 넘습니다. 자료를 확인하세요.')
    return hourly,integer,denominator


def added_cost(line, hours, quantity, wages, day, profile=None):
    from expense_engine import decimal, exact, iso, text
    from labor_engine import norm_role

    def amount(key, label):
        basis = text(line.get(key+'_review'),label+' 근거')
        mode = line.get(key+'_mode')
        if mode=='none':return D(0),basis
        if mode=='quoted':return decimal(line.get(key+'_krw')),basis
        raise ValueError(label+'를 별도 금액 또는 근거 있는 미발생으로 확인하세요.')

    mode=line.get('operating_mode')
    if mode=='separate':
        return D(0),{'mode':mode,'operating_review':text(line.get('operating_review'),'별도 운전경비 처리 근거'),
                    'transport_review':text(line.get('transport_review'),'별도 수송비 처리 근거')}
    if mode!='calculated' or line.get('fuel_unit')!='L' or line.get('operating_confirmed') is not True:
        raise ValueError('L 단위 주연료와 적용 범위 및 운전경비 중복을 확인하세요.')
    fuel=text(line.get('fuel_type'),'주연료 종류')
    fuel_source=text(line.get('fuel_source'),'지역 연료 단가 출처')
    fuel_date=text(line.get('fuel_date'),'지역 연료 단가 적용일')
    if iso(fuel_date)>iso(day):raise ValueError('연료 단가 적용일이 설계 기준일보다 늦습니다.')
    per_hour=decimal(line.get('litres_per_hour')); price=decimal(line.get('fuel_krw_per_litre'))
    misc=decimal(line.get('misc_percent'),allow_zero=True)
    misc_basis=text(line.get('misc_basis'),'잡재료율 및 주연료비 적용 근거')
    if line.get('misc_on_fuel') is not True or (misc>100 and
            (not profile or profile['editable'].get('misc_percent')!=line.get('misc_percent'))):
        raise ValueError('공식 자료에서 주연료비 비율로 확인된 잡재료만 적용합니다.')
    role=text(line.get('operator_role'),'공식 자료의 운전원 직종')
    wage=(wages or {}).get(norm_role(role))
    if not wage or not wage.get('krw_per_day') or wage.get('flag')!='normal':
        state={'unreported':'미공표','limited_sample':'제한 표본'}.get((wage or {}).get('flag'),'확정 노임 없음')
        raise ValueError(f'{role} 노임 {state}으로 운전경비 자동 계산을 보류합니다. '
                         '확인한 별도 견적이 있으면 운전경비를 별도 검토 기록으로 바꾸고 경비에 금액과 근거를 입력하세요.')
    operators=decimal(line.get('operator_count')); operator_hours=decimal(line.get('operator_hours'))
    if operators!=operators.to_integral_value() or operator_hours>hours:
        raise ValueError('대당 운전원 수는 정수이며 운전원 실작업시간은 장비 운전시간 이하입니다.')
    other,other_basis=amount('other_operation','기타 운전 노무비')
    transport,transport_basis=amount('transport','수송비')
    fuel_cost=quantity*hours*per_hour*price
    operator_cost=quantity*operators*operator_hours*D(wage['krw_per_day'])/D(wage['hours_per_day'])
    extra=fuel_cost*(1+misc/100)+operator_cost+other+transport
    return extra,{'mode':mode,'fuel_type':fuel,'fuel_source':fuel_source,'fuel_date':fuel_date,'litres_per_hour':exact(per_hour),
                  'fuel_krw_per_litre':exact(price),'misc_percent':exact(misc),'misc_basis':misc_basis,
                  'operator_role':role,'operator_count':exact(operators),'operator_hours':exact(operator_hours),
                  'operator_daily_wage':wage['krw_per_day'],'wage_hours':wage['hours_per_day'],'wage_evidence':wage.get('evidence'),
                  'other_operation_krw':exact(other),'other_operation_review':other_basis,
                  'transport_krw':exact(transport),'transport_review':transport_basis}


def machine_basis(line, price, coeff, exponent, wages, day, profile=None):
    from expense_engine import decimal, exact, text
    q=decimal(line.get('quantity')); hours=decimal(line.get('hours')); managed=hours
    entries=line.get('daily_hours')
    daily=[]
    if entries not in (None,'',[]):
        if isinstance(entries,str):entries=entries.split(',')
        if not isinstance(entries,list) or not 1<=len(entries)<=366:
            raise ValueError('대당 일별 운전시간을 쉼표로 구분해 입력하세요.')
        daily=[decimal(v) for v in entries]
        if any(v>24 for v in daily) or sum(daily)!=hours:
            raise ValueError('일별 운전시간은 하루 24시간 이하이고 합계는 대당 전체 운전시간과 같아야 합니다.')
        managed=sum(min(v,D(8)) for v in daily)
    elif line.get('within_8h_per_day') is not True:
        raise ValueError('1일 8시간을 넘는 경우 대당 일별 운전시간을 확인하세요.')
    harsh=D(0)
    if line.get('harsh_work') is True:
        text(line.get('harsh_basis'),'장비 기종과 작업 조건의 원문 근거')
        if line.get('harsh_machine') not in ('굴착기(무한궤도)','로더(무한궤도)') or line.get('harsh_confirmed') is not True:
            raise ValueError('가혹 작업은 근거를 확인한 무한궤도 굴착기·로더만 지원합니다.')
        if line.get('harsh_ground')=='암석작업':harsh=D(20)
        elif (line.get('harsh_ground')=='전석섞인토사' and D(30)<=decimal(line.get('boulder_ratio'))<=100
              and decimal(line.get('boulder_size'))>=D('0.5')):harsh=D(10)
        else:raise ValueError('8-1-7의 전석 0.5㎥ 이상과 혼입율 30% 이상을 확인하세요.')
    elif line.get('harsh_work') is not False:
        raise ValueError('가혹 작업 해당 여부를 확인하세요.')
    mode=line.get('operating_mode','separate')
    extra,operating=added_cost({**line,'operating_mode':mode},hours,q,wages,day,profile)
    wear=(coeff['depreciation']+coeff['maintenance'])*(1+harsh/100)
    combined=wear+coeff['management']
    full,ci,ce=hourly_rate(price,combined,exponent)
    excess,wi,we=hourly_rate(price,wear,exponent)
    raw=q*(managed*full+(hours-managed)*excess)+extra
    basis={'quantity':exact(q),'hours':exact(hours),'coefficient_sum':exact(combined),'coefficient_int':ci,
           'divisor_exponent':ce,'krw_per_hour':exact(full),'excluded_cost_reviews':{
           'operating':operating.get('operating_review') or '주연료·잡재료·운전 노무비를 이 경비에서 계산',
           'transport':operating['transport_review']}}
    if daily or harsh or mode=='calculated':
        # The exported inputs are fixed, but Excel still evaluates them as binary doubles.
        # Reject unsupported precision before publishing two different won totals.
        excel=float(q)*(float(managed)*float(full)+(float(hours)-float(managed))*float(excess))
        if mode=='calculated':
            def entered(key):
                return float(operating[key])
            excel+=float(q)*float(hours)*entered('litres_per_hour')*entered('fuel_krw_per_litre')*(1+entered('misc_percent')/100)
            excel+=float(q)*entered('operator_count')*entered('operator_hours')*entered('operator_daily_wage')/entered('wage_hours')
            excel+=entered('other_operation_krw')
            excel+=entered('transport_krw')
        if raw>D('1e13') or not 0<=excel<=1e13 or int(excel)!=int(raw):
            raise ValueError('입력한 정밀도에서 Excel과 원 미만 절사가 일치하지 않습니다. 자료 단위를 확인하세요.')
        basis.update(managed_hours=exact(managed),daily_hours=[exact(v) for v in daily],wear_hourly=exact(excess),
                     wear_int=wi,wear_divisor_exponent=we,harsh_percent=exact(harsh),
                     harsh_basis=line.get('harsh_basis') if harsh else None,operating=operating)
    return raw,basis
