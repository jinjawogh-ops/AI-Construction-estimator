"""2026 standard 1-2-9, verified against physical PDF page 75."""
from decimal import Decimal as D, localcontext
from fractions import Fraction
from duplicate_scope import fingerprint


APPLY = '소규모 기준 적용'
EXTERNAL = '외부 제약으로 실제 물량 적용'
EXTERNAL_REVIEW = '외부 제약 · 계획 시공량 검토 필요'
EXTERNAL_HOLD = '외부 제약에 따른 계획 시공량과 소요일수의 적용 기준을 추가로 검토해야 합니다. 근거 확인 전에는 공량을 확정하지 않습니다.'
COMPOSITE = '복합 공종 시공으로 실제 물량 적용'
MIXED = '강관비계 규격 혼재 · 소요일수 1일 이상 검토'
MIXED_HOLD = '1-2-9 [주]③: 검토·Excel에서 같은 강관비계 작업의 규격별 실측량과 소요일수를 확인하세요. 1일 미만의 혼재 보정은 별도 산정이 필요합니다.'
UNKNOWN = '확인 필요'
SOURCE = '1725eebbb4884f59c9e945727df14436e64d53aa5e09b8fc3aed276b96ecbc5b'
OPTIONS = [APPLY, EXTERNAL_REVIEW, COMPOSITE, UNKNOWN]
LABEL = '공통 1-2-9 작업물량 제한(PDF 75쪽)을 어떻게 적용하나요?'
BASIS = '동일 작업의 총 실측 물량·규격과 선택 판단의 근거'
GROUP_HOLD = '같은 품셈의 소규모 작업이 여러 품에 있습니다. 동일 구간의 물량을 합산하고, 규격 혼재는 원문 [주]③의 소요일수 판단을 감독자가 확인하세요.'


def hold(out, message):
    out.update(status='review_required', resources=[])
    out['blockers'].append(message)
    return out


def apply(out, answers, *, mixed_review=None):
    eligible = [r for r in out['resources'] if r['kind'] in ('labor','equipment') and 'daily_output' in r]
    if not eligible:
        return out
    choice = answers.get('small_quantity')
    external = choice in (EXTERNAL, EXTERNAL_REVIEW)
    def basis_row(row):
        return D(row['quantity']), D(row.get('base_daily_output', row['daily_output']))
    groups = {(r['phase'], *basis_row(r), D(r['daily_output'])) for r in eligible}
    candidate = (answers.get('rule_key') == '공통:2-7-1' and out['document_hash']==SOURCE and len(groups)==1)
    if candidate and not external:
        phase, actual, base, rate = next(iter(groups))
        if phase == 'install_remove' and base in (55,45,40):
            out['mixed_candidate'] = {'phase':phase,'actual':str(actual),'daily':str(base),
                                      'height':str(answers.get('height_m')),
                                      'plain':base==rate and answers.get('site_net')=='보호망 포함'}
    supports_mixed=out.get('mixed_candidate',{}).get('plain')
    options = OPTIONS[:-1]+([MIXED] if supports_mixed else [])+[UNKNOWN]
    same_group = len({(actual,base) for _,actual,base,_ in groups}) == 1
    guide = {'rows':[{'phase':phase,'actual':str(actual),'daily':str(base),'adjusted_daily':str(rate)}
                     for phase,actual,base,rate in sorted(groups)],
             'single_basis':same_group and all(base == rate for _,_,base,rate in groups)}
    if external:
        review = {'key':'small_quantity','label':LABEL,'kind':'select','options':options,'small_review':guide}
        if 'question_schema' in out:
            out['question_schema'].append(review)
        out['questions'].append(review)
        return hold(out, EXTERNAL_HOLD)
    if choice==MIXED and not supports_mixed:
        return hold(out,MIXED_HOLD)
    # The two phases of an integrated scaffold can have different source outputs.
    if all(actual >= max(base, rate) for _, actual, base, rate in groups):
        return out
    if out['document_hash']!=SOURCE:
        return hold(out, '이 원문 버전의 소규모 작업물량 제한을 확인한 뒤 산출하세요.')
    if answers.get('_small_quantity_group_hold') is True:
        return hold(out, GROUP_HOLD)
    basis = answers.get('small_quantity_basis')
    choice_valid = choice in (APPLY, COMPOSITE, MIXED) and choice in options
    basis_valid = (isinstance(basis,str) and 5 <= len(basis.strip()) <= 1000 and
                   answers.get('small_quantity_basis_choice') == choice)
    for key, label, kind, choices, valid in (
        ('small_quantity', LABEL, 'select', options, choice_valid),
        ('small_quantity_basis', BASIS, 'text', None, basis_valid),
    ):
        if key == 'small_quantity_basis' and not choice_valid:
            continue
        question = {'key':key,'label':label,'kind':kind,'options':choices,'small_review':guide}
        if 'question_schema' in out:
            out['question_schema'].append(question)
        if not valid:
            out['questions'].append(question)
    if not choice_valid:
        return hold(out, '1-2-9 적용 방법을 먼저 선택하세요. 현장 조건이 확인될 때까지 공량을 보류합니다.')
    if not basis_valid:
        message = ('적용 방법이 바뀌었습니다. 현재 방법을 선택한 근거를 다시 확인하세요.'
                   if isinstance(basis,str) and len(basis.strip()) >= 5 and answers.get('small_quantity_basis_choice') != choice
                   else '선택한 방법을 뒷받침하는 현장 근거를 5~1,000자로 입력하세요.')
        out.setdefault('question_issues', []).append({'field':'small_quantity_basis','code':'small_quantity_basis_required','message':message})
        return hold(out, message)
    if choice==MIXED and not mixed_review:
        return hold(out,MIXED_HOLD)
    if choice==APPLY:
        if any(base != rate for _,_,base,rate in groups):
            return hold(out, '보호망 등 개별 시공량 보정과 1-2-9의 적용 순서에 대한 원문 근거를 확인하세요.')
        if not same_group:
            return hold(out, '설치·해체 또는 규격의 일당·실측 물량이 다릅니다. 단계와 규격별 총량 및 소요일수를 검토하세요.')
    out['small_quantity'] = {'code':'1-2-9','pdf_page':75,'document_hash':SOURCE,
                             'choice':choice,'basis':basis.strip()}
    if choice==MIXED:
        out['small_quantity']['mixed_review']=mixed_review
    for r in eligible:
        actual, base = basis_row(r)
        with localcontext() as ctx:
            ctx.prec=40
            q = actual if choice!=APPLY or actual>=base else base/2 if actual<=base/2 else base
            r['small_quantity'] = {'actual':format(actual,'f'),'base':format(base,'f'),
                                   'applied':format(q,'f'),'raise_minimum':choice==APPLY}
            r['amount']=format(q/D(r['daily_output'])*D(r['factor']),'f')
    return out


def mixed_scaffold_review(evaluated, saved):
    """Bind a supervisor's decision to the reviewed source rows and draft inputs."""
    rows=[]
    for i,item,name,result in evaluated:
        if result and (candidate:=result.get('mixed_candidate')):
            rows.append({'item':i,'work_name':name,**candidate,
                         'signature':item.get('duplicate_signature') or fingerprint([i,item])})
    if not rows:
        return None
    choices={i:item.get('answers',{}).get('small_quantity') for i,item,_,_ in evaluated}
    distinct=len({row['daily'] for row in rows})
    incompatible=distinct>=2 and any(choices[row['item']]==COMPOSITE and D(row['actual'])<D(row['daily'])
                                      for row in rows)
    if not incompatible and not any(choices[row['item']]==MIXED for row in rows):
        return None
    exact=sum(Fraction(row['actual'])/Fraction(row['daily']) for row in rows)
    with localcontext() as ctx:
        ctx.prec=40
        for row in rows:
            row['days']=format(D(row['actual'])/D(row['daily']),'.8f')
        days=format(D(exact.numerator)/D(exact.denominator),'.8f')
    signature=fingerprint(['1-2-9 [주]③',rows])
    reviewer,separator,basis=saved.get(signature,'').partition(' | ')
    eligible=(2<=len(rows)==distinct and exact>=1 and not incompatible and all(row['plain'] for row in rows) and
              all(choices[row['item']]==MIXED or D(row['actual'])>=D(row['daily']) for row in rows))
    return {'signature':signature,'rows':rows,'days':days,
            'eligible':eligible,'incompatible':incompatible,
            'approved':eligible and bool(separator and reviewer.strip() and len(basis.strip())>=5),
            'reviewer':reviewer if separator else '', 'basis':basis if separator else ''}
