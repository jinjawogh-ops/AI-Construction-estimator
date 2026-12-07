"""TASK-010G: a work item with no applicable standard, priced by a reviewed direct quote.

The quote states why no standard applies, its source and date, the work scope and quantity, whether VAT and indirect
costs are excluded, that it does not overlap another item, and the supervisor's final review. Amounts split into
direct material / labor / expense are counted in those direct costs; a component of 0 needs its own reason (labor is
never 0 just because no standard exists). A lump sum whose split is unknown is shown as a reference amount only and
keeps the official direct cost total open. Indirect cost, profit and VAT are never computed here.
"""
from __future__ import annotations

from expense_engine import decimal, exact, iso, money, text

PARTS = (('material', '재료비'), ('labor', '노무비'), ('expense', '직접경비'))
RESULT = {'status': 'direct_quote', 'resources': [], 'includes': [], 'separate_review': [], 'pending_cost_rules': [], 'rule_provenance': [],
          'division': '직접견적', 'code': '—', 'standard_title': '표준품셈 없음 · 직접견적', 'source_pdf_pages': [], 'record_id': None,
          'rule_id': None, 'blockers': [], 'questions': []}


def validate(q, design_date):
    if not isinstance(q, dict):
        raise ValueError('직접견적 입력 형식 오류')
    out = {'no_standard_reason': text(q.get('no_standard_reason'), '품셈 없음 또는 직접 적용 곤란 사유'),
           'source': text(q.get('source'), '견적 출처'), 'source_date': text(q.get('source_date'), '견적 작성일'),
           'scope': text(q.get('scope'), '작업 범위'), 'unit': text(q.get('unit'), '견적 단위')}
    if iso(out['source_date']) > iso(design_date):
        raise ValueError('견적 작성일이 설계기준일보다 늦습니다.')
    out['quantity'] = exact(decimal(q.get('quantity')))
    if q.get('vat_included') is not False:
        raise ValueError('VAT 포함 여부를 확인하고 VAT를 제외한 금액으로 입력하세요(직접공사비 범위).')
    if q.get('indirect_included') is not False:
        raise ValueError('간접비·일반관리비·이윤 포함 여부를 확인하고 직접비만 입력하세요(자동 산정하지 않음).')
    if q.get('no_overlap') is not True:
        raise ValueError('다른 품목(품셈 계산·자재·경비)과 중복되지 않는지 확인하세요.')
    if q.get('supervisor_confirmed') is not True:
        raise ValueError('감독자 최종 검토 확인이 필요합니다.')
    out['reviewer'] = text(q.get('reviewer'), '검토 감독자', )
    mode = q.get('breakdown')
    if mode == 'lump_sum':
        out.update(status='reference_only', reference_krw=money(decimal(q.get('lump_sum_krw'))),
                   components={k: None for k, _ in PARTS})
        return out
    if mode != 'itemized':
        raise ValueError('견적 금액이 재료비·노무비·직접경비로 구분되는지 선택하세요.')
    parts, zero = {}, q.get('zero_reasons') or {}
    for k, label in PARTS:
        v = q.get(f'{k}_krw')
        if v in (None, ''):
            raise ValueError(f'견적의 {label} 금액을 입력하세요(없으면 0과 그 사유).')
        amount = money(decimal(v, allow_zero=True))
        if amount == 0:
            text(zero.get(k) if isinstance(zero, dict) else None, f'{label} 0원 사유')
        parts[k] = amount
    if not sum(parts.values()):
        raise ValueError('견적 금액이 0원입니다.')
    out.update(status='itemized', components=parts, zero_reasons={k: zero[k] for k in parts if parts[k] == 0}, reference_krw=sum(parts.values()))
    return out
