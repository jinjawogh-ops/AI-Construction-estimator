"""TASK-007: work quantities from supervisor-entered dimensions (local Decimal, no AI).

Every row keeps the values and units as entered, the values converted to metres and the row quantity.
Constants come only from the registered 2026 original: unit weights (공통부문 1-2-4/3, PDF 66–67)
and the insulation volume per metre V = π/4 (d1² − d0²) (기계설비 13-3-1 [주]⑨, PDF 818). Anything else
(grating weight per ㎡, pipe outside diameter) must be entered with its source; nominal size (100A) is never
turned into an outside diameter.
"""
from __future__ import annotations
from decimal import Decimal as D, InvalidOperation, localcontext
from unicodedata import normalize

PI = D('3.141592653589793238462643383279502884197')
TO_M = {'m': D(1), 'mm': D('0.001')}
DENSITY = {'강·주강·단철': '7850', '스테인리스 STS304': '7930', '스테인리스 STS430': '7700', '주철': '7250'}  # kg/㎥, PDF 67
DENSITY_SOURCE = '공통부문 1-2-4/3 일반 추정 단위중량, PDF 67쪽(인쇄 11쪽), 적용 설명 PDF 66쪽'
TYPES = {
    'length': ('m', '길이 × 개수', ('length',)),
    'area': ('㎡', '가로 × 세로 × 개수 (철판·그레이팅 면적 포함)', ('width', 'length')),
    'scaffold': ('㎡', '직사각형 측면 면적 · 설치 길이(m) × [상단 높이(m) − 하단 높이(m)] × 개소수. 측정면과 적용 면적은 사용자 검토 대상', ('length', 'bottom', 'top')),
    'plate_weight': ('kg', '가로 × 세로 × 두께 × 단위중량 × 개수 (일반 철판)', ('width', 'length')),
    'grating_weight': ('kg', '가로 × 세로 × ㎡당 중량(입력 근거) × 개수', ('width', 'length')),
    'insulation_volume': ('㎥', 'π/4 × (d1² − d0²) × 길이 × 개수, d1 = d0 + 2 × 두께', ('length',)),
}
LIMIT = 100
NAMES = {'length': '길이', 'width': '가로', 'bottom': '하단 높이', 'top': '상단 높이', 'count': '개수'}


def work_unit(unit):
    text = normalize('NFKC', unit).strip().casefold() if isinstance(unit, str) else ''
    return {'ea':'개', 'm^2':'m2', 'm^3':'m3', '킬로그램':'kg', '톤':'t'}.get(text, text)


def work_conversion(source, target):
    source, target = work_unit(source), work_unit(target)
    if source and source == target:
        return 0
    return {('kg','t'):-3, ('t','kg'):3}.get((source, target))


def shift_work_quantity(value, shift):
    sign, digits, exponent = D(value).as_tuple()
    return D((sign, digits, exponent + shift))


def num(row, key, label, zero=False):
    v = row.get(key)
    if isinstance(v, bool) or v in (None, ''):
        raise ValueError(f'{label}: 값이 없습니다.')
    try:
        n = D(str(v))
    except InvalidOperation:
        raise ValueError(f'{label}: 숫자가 아닙니다.') from None
    if not n.is_finite() or n < 0 or (n == 0 and not zero) or n > D('1e9') or len(str(v)) > 40:
        raise ValueError(f'{label}: ' + ('0 이상' if zero else '0보다 큰') + ' 유한한 값이어야 합니다.')
    if n and n.adjusted() < -12:
        raise ValueError(f'{label}: 지원하는 입력 정밀도(1E-12) 미만입니다.')
    return n


def compute(kind, rows, output_unit=None):
    """-> {'kind','unit','quantity','rows':[...],'formula','sources'}. Raises ValueError for anything not computable."""
    if kind not in TYPES:
        raise ValueError('지원하지 않는 물량산출 유형입니다.')
    unit, formula, dims = TYPES[kind]
    if not isinstance(rows, list) or not rows or len(rows) > LIMIT:
        raise ValueError(f'산출 행을 1~{LIMIT}개 입력하세요.')
    if kind.endswith('weight'):
        if output_unit not in (None, 'kg', 't'):
            raise ValueError('중량 단위는 kg 또는 t입니다.')
        unit = output_unit or 'kg'
    out, total, sources = [], D(0), set()
    with localcontext() as ctx:
        ctx.prec = 40
        for i, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise ValueError(f'{i}행 형식 오류')
            tag = f"{i}행({row.get('label') or '이름 없음'})"
            du = row.get('dim_unit')
            if du not in TO_M:
                raise ValueError(f'{tag}: 치수 단위(m/mm)를 선택하세요.')
            count = num(row, 'count', tag + ' 개수')
            if count != count.to_integral_value():
                raise ValueError(f'{tag}: 개수는 정수입니다.')
            m = {k: num(row, k, f'{tag} {NAMES[k]}', zero=k == 'bottom') * TO_M[du] for k in dims}
            item = {'label': str(row.get('label') or '')[:100], 'dim_unit': du, 'entered': {k: str(row.get(k)) for k in dims + ('count',)},
                    'metres': {k: format(v, 'f') for k, v in m.items()}}
            if kind == 'length':
                q = m['length'] * count
            elif kind == 'area':
                q = m['width'] * m['length'] * count
            elif kind == 'scaffold':
                if m['top'] <= m['bottom']:
                    raise ValueError(f'{tag}: 상단 높이가 하단 높이보다 커야 합니다.')
                q = m['length'] * (m['top'] - m['bottom']) * count
            elif kind == 'plate_weight':
                t = num(row, 'thickness_mm', tag + ' 두께(mm)')
                rho = DENSITY.get(row.get('material'))
                if rho is None:
                    raise ValueError(f'{tag}: 원문 단위중량 표의 재질을 선택하세요(그레이팅은 철판 산식 사용 불가).')
                item.update(thickness_mm=str(row['thickness_mm']), material=row['material'], density_kg_m3=rho)
                q = m['width'] * m['length'] * t / 1000 * D(rho) * count
                sources.add(DENSITY_SOURCE)
            elif kind == 'grating_weight':
                w = num(row, 'unit_weight_kg_m2', tag + ' ㎡당 중량(kg/㎡)')
                src = str(row.get('unit_weight_source') or '').strip()
                if not src or len(src) > 300:
                    raise ValueError(f'{tag}: 그레이팅 ㎡당 중량의 근거(제조사 규격·도면 등)를 입력하세요. 철판 두께×밀도로 계산하지 않습니다.')
                item.update(unit_weight_kg_m2=str(row['unit_weight_kg_m2']), unit_weight_source=src)
                q = m['width'] * m['length'] * w * count
                sources.add('그레이팅 ㎡당 중량: ' + src)
            else:
                d0 = num(row, 'outer_diameter_mm', tag + ' 배관 외경(mm)') / 1000
                t = num(row, 'thickness_mm', tag + ' 보온 두께(mm)') / 1000
                src = str(row.get('outer_diameter_source') or '').strip()
                if not src or len(src) > 300:
                    raise ValueError(f'{tag}: 배관 외경의 근거(실측·KS 규격 등)를 입력하세요. 호칭경(A)을 외경으로 바꾸지 않습니다.')
                d1 = d0 + 2 * t
                item.update(outer_diameter_mm=str(row['outer_diameter_mm']), outer_diameter_source=src, thickness_mm=str(row['thickness_mm']),
                            insulation_outer_diameter_m=format(d1, 'f'))
                q = PI / 4 * (d1 * d1 - d0 * d0) * m['length'] * count
                sources.add('기계설비 13-3-1 [주]⑨, PDF 818쪽. 91mm 이상 관 보온품 식의 V(1m당 부피) 정의. 표시값은 원통의 기하 체적이며 품 적용은 별도 검토')
            if unit == 't':
                q = q / 1000
            item['quantity'] = format(q.normalize(), 'f')
            out.append(item)
            total += q
        if not D('1e-12') <= total <= D('1e12'):
            raise ValueError('합계 물량이 계산 엔진의 입력 범위(1E-12~1E12)를 벗어났습니다.')
    return {'kind': kind, 'unit': unit, 'quantity': format(total.normalize(), 'f'), 'rows': out, 'formula': formula, 'sources': sorted(sources)}
