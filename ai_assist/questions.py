"""Condition schemas and the local question engine (D47, §8).

A condition schema lists what a standard needs to be applied (row/column selectors, applicability,
output adjustments, quantities) with the evidence IDs behind each condition and its calculation effect.
Options for selectors are taken from the source table labels, never typed in by hand.

Question rules: one condition per question; already answered conditions are not asked again;
'확인 필요' is always a separate option; '해당 없음' only exists where the condition allows it and is
exclusive; an unanswered or '확인 필요' condition stays pending (never treated as '해당 없음');
installation and removal quantities are separate conditions and never assumed equal; separately
counted items are notices, not options of the base work.
"""
from __future__ import annotations
from .evidence import compact
from .rules import classify_note

UNKNOWN = '확인 필요'
NONE = '해당 없음'
SPECIAL = ['고소작업', '협소작업', '중량물 취급', '출입·작업시간 통제', '야간작업']
SCHEMA_REVISION = 'calc-record-v1'


def _cells(ev, **kw):
    return [e for e in ev if e['kind'] == 'cell' and all(e.get(k) == v for k, v in kw.items())]


def _notes(ev, kind=None, contains=None):
    out = []
    for e in ev:
        if e['kind'] != 'note':
            continue
        if kind and classify_note(e['text'])['kind'] != kind:
            continue
        if contains and contains not in e['text']:
            continue
        out.append(e)
    return out


def _special():
    return {'key': 'special', 'label': '특수 작업조건', 'kind': 'multi', 'options': SPECIAL, 'allow_none': True,
            'effect': 'surcharge', 'evidence_ids': [], 'note': '선택 시 근거별 할증 검토(자동 적용 없음)'}


def scaffold_schema(code, ev, record_id):
    """2-7-2 / 2-7-3: method selects the standard, height band selects the column, net adjusts output."""
    heights = []
    for e in _cells(ev, unit='㎡'):
        h = e['col_path'][-1]
        if h not in heights:
            heights.append(h)
    net = _notes(ev, 'multiply_daily_output')
    sep = _notes(ev, 'separate_cost') + _notes(ev, 'related_standard')
    return {'code': code, 'source': f'calculation_records:{record_id}', 'conditions': [
        {'key': 'method', 'label': '작업방법', 'kind': 'select', 'allow_none': False, 'effect': 'standard_select',
         'options': ['인력 (2-7-2)', '양중장비 사용 (2-7-3)'], 'evidence_ids': [], 'value_map': {'인력 (2-7-2)': 'manual', '양중장비 사용 (2-7-3)': 'lifting'}},
        {'key': 'phase', 'label': '작업 구분', 'kind': 'select', 'allow_none': False, 'effect': 'row_select',
         'options': ['설치', '해체', '설치 및 해체'], 'evidence_ids': sorted({e['evidence_id'] for e in _cells(ev, unit='㎡')})[:2]},
        {'key': 'height_band', 'label': '설치 높이 구간', 'kind': 'select', 'allow_none': False, 'effect': 'column_select',
         'options': heights + ['30m 초과(별도 산정)'], 'evidence_ids': [e['evidence_id'] for e in _cells(ev, unit='㎡')][:3]},
        {'key': 'protection_net', 'label': '비계주위 보호망 시공 여부', 'kind': 'select', 'allow_none': False,
         'effect': 'output_adjustment', 'options': ['시공', '미시공'], 'evidence_ids': [e['evidence_id'] for e in net],
         'adjustment': classify_note(net[0]['text']) if net else None},
        _special()],
        'quantities': [{'key': 'install_m2', 'label': '설치 물량(㎡)', 'phase': '설치', 'unit': '㎡'},
                       {'key': 'remove_m2', 'label': '해체 물량(㎡)', 'phase': '해체', 'unit': '㎡'}],
        'separate_items': [{'evidence_id': e['evidence_id'], 'text': e['text']} for e in sep]}


def insulation_schema(code, ev, record_id):
    """4-1-4: diameter row, material column, thickness/reuse/cutting applicability (note ①)."""
    rows, mats = [], []
    for e in _cells(ev):
        if e['row_path'][-1] not in rows:
            rows.append(e['row_path'][-1])
        if e['col_path'][0] not in mats:
            mats.append(e['col_path'][0])
    scope = _notes(ev, contains='50mm')
    sep = _notes(ev, 'separate_cost')
    ids = [e['evidence_id'] for e in scope]
    return {'code': code, 'source': f'calculation_records:{record_id}', 'conditions': [
        {'key': 'diameter', 'label': '배관 규격(㎜)', 'kind': 'select', 'allow_none': False, 'effect': 'row_select',
         'options': rows + ['표에 없는 규격(보류)'], 'evidence_ids': [_cells(ev)[0]['evidence_id']]},
        {'key': 'material', 'label': '보온재 종류', 'kind': 'select', 'allow_none': False, 'effect': 'column_select',
         'options': mats, 'evidence_ids': [_cells(ev)[0]['evidence_id']]},
        {'key': 'thickness_le_50', 'label': '보온두께 50mm 이하 여부', 'kind': 'select', 'allow_none': False,
         'effect': 'applicability', 'options': ['50mm 이하', '50mm 초과(4-1-4 적용 보류)'], 'evidence_ids': ids},
        {'key': 'reuse', 'label': '보온재 재사용 여부', 'kind': 'select', 'allow_none': False, 'effect': 'applicability',
         'options': ['재사용하지 않음', '재사용 고려(4-1-4 적용 보류)'], 'evidence_ids': ids},
        {'key': 'cut_removal', 'label': '절단 해체 여부', 'kind': 'select', 'allow_none': False, 'effect': 'applicability',
         'options': ['절단하여 해체', '절단 해체 아님(4-1-4 적용 보류)'], 'evidence_ids': ids},
        _special()],
        'quantities': [{'key': 'quantity_m', 'label': '해체 물량(m)', 'phase': '해체', 'unit': 'm'}],
        'separate_items': [{'evidence_id': e['evidence_id'], 'text': e['text']} for e in sep]}


BUILDERS = {'2-7-2': scaffold_schema, '2-7-3': scaffold_schema, '4-1-4': insulation_schema}


def from_ai_draft(code, parsed):
    """Draft schema from an AI draft's conditions for one standard (status 'draft' until reviewed)."""
    conds = []
    for c in parsed.get('conditions', []):
        if not any(e.split(':')[0] == code for e in c.get('evidence_ids', [])):
            continue
        opts = [o for o in c['options'] if compact(o) not in (compact(UNKNOWN), compact(NONE))]
        conds.append({'key': c['key'], 'label': c['label'], 'kind': 'select', 'allow_none': False,
                      'effect': c['effect'], 'options': opts, 'evidence_ids': c['evidence_ids']})
    return {'code': code, 'source': 'ai_draft', 'conditions': conds, 'quantities': [], 'separate_items': []}


def questions(schema, answers):
    """Pending questions for a schema given answers {key: value}. Never fills a value by assumption."""
    out = []
    for c in schema['conditions']:
        v = answers.get(c['key'])
        if c['kind'] == 'multi':
            vals = v if isinstance(v, list) else []
            valid = vals and all(x in c['options'] + [NONE] for x in vals) and len(set(vals)) == len(vals) \
                and not (NONE in vals and len(vals) > 1)
            if valid:
                continue
            state = 'invalid' if vals else 'unanswered'
            if v == [UNKNOWN] or v == UNKNOWN:
                state = 'needs_confirmation'
        else:
            if v in c['options']:
                continue
            state = 'needs_confirmation' if v == UNKNOWN else 'invalid' if v not in (None, '') else 'unanswered'
        options = list(c['options']) + ([NONE] if c.get('allow_none') else []) + [UNKNOWN]
        out.append({'key': c['key'], 'label': c['label'], 'kind': c['kind'], 'options': options, 'state': state,
                    'exclusive': [NONE, UNKNOWN] if c['kind'] == 'multi' else None,
                    'effect': c['effect'], 'evidence_ids': c['evidence_ids']})
    phase = answers.get('phase')
    has_phase = any(c['key'] == 'phase' for c in schema['conditions'])
    for q in schema.get('quantities', []):
        if has_phase and (phase not in ('설치', '해체', '설치 및 해체') or q['phase'] not in phase):
            continue  # ask the phase first; then only the quantities of the chosen phases, each separately
        v = answers.get(q['key'])
        try:
            ok = v is not None and not isinstance(v, bool) and float(v) > 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            out.append({'key': q['key'], 'label': q['label'], 'kind': 'number', 'options': None,
                        'state': 'unanswered', 'effect': 'quantity', 'evidence_ids': [],
                        'note': '설치·해체 물량은 각각 입력(같다고 가정하지 않음)'})
    return out


def notices(schema):
    return [{'evidence_id': s['evidence_id'], 'text': s['text'], 'type': 'separate_or_related'}
            for s in schema.get('separate_items', [])]
