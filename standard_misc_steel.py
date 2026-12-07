"""TASK-010G: 기계설비 9-1-2 잡철물 제작 및 설치 (PDF 757-758) as a reviewed rule.

The ton table is read by the common per-unit processor. The remark's two corrections become labor adjustments
(-10% only for '제품 설치' simple installation, +30% for complex members, never both), and [주]⑦ gives two rates by
steel kind that are kept apart: tool cost and light equipment as a direct expense, 잡재료비 as a direct material
cost. Every note is identified by its own words, so a changed source stops registration. Use for grating or other
work outside [주]① needs the supervisor's confirmation of the analogy; it is never applied automatically.
"""
from __future__ import annotations

import re
from decimal import Decimal as D

from ai_assist.evidence import compact

TYPES = ['제품 설치', '규격철물 설치', '현장제작 설치']
STEEL = ['일반철재', '경량철재']
ROLES = [{'match': r, 'kind': 'labor'} for r in ('철공', '용접공', '특별인부', '보통인부')]
NOTES = [  # (phrase, role)
    ('관로뚜껑, Sole Plate', 'remark'),
    ('본 품은 철판, 앵글, 파이프', 'scope'),
    ('② 제품 설치는', 'type'), ('③ 규격철물 설치는', 'type'), ('④ 현장제작 설치는', 'type'),
    ('⑤ 주문제작', 'special'), ('⑥ 잡철물 설치를 위한 장비', 'equipment'), ('⑦ 공구손료 및 경장비', 'rates'),
]


def rule_payload(doc, con, sec, ev, spec, digest):
    from standard_rules import EXTRACTOR_VERSION, SPEC_VERSION, plain, require, sha, table_lines
    require(set(spec) == {'spec', 'division', 'code', 'page', 'calculation_type', 'phase', 'misc_steel'} and spec['misc_steel'] is True
            and spec['spec'] == SPEC_VERSION and spec['code'] == '9-1-2' and spec['page'] == 757 and spec['division'] == '기계설비'
            and spec['calculation_type'] == 'per_unit' and spec['phase'] == 'install', '잡철물 규칙은 9-1-2 PDF 757쪽 설치 단위당 품으로만 지정합니다.')
    tables = {t['table_no']: t for t in sec['tables']}
    require(set(tables) == {1, 2} and tables[1]['status'] == 'complete' and (tables[1]['basis'] or '').replace(' ', '') == 'ton당'
            and tables[2]['status'] == 'complete', '9-1-2 본표(ton당)와 [주]⑦ 요율표를 완전한 표로 확인하지 못했습니다.')
    cells = [e for e in ev if e['kind'] == 'cell']
    selectors = [{'key': 'install_type', 'label': '설치 유형 ([주]② 제품 설치 · ③ 규격철물 설치 · ④ 현장제작 설치)', 'kind': 'choice', 'values': TYPES},
                 {'key': 'steel', 'label': '철재 구분', 'kind': 'choice', 'values': STEEL}]
    lines, unavailable, selectors = table_lines({'roles': ROLES, 'selectors': selectors}, [c for c in cells if c['table_no'] == 1], 'per_unit', ['install'])
    require(len(lines) == 6 and not unavailable, '9-1-2 본표의 설치 유형·철재 구분 6열을 모두 확인하지 못했습니다.')
    rates = {}
    for c in (c for c in cells if c['table_no'] == 2):
        require(c['unit'] == '%' and re.fullmatch(r'\d+(?:\.\d+)?', c['value'] or '') and c['col_path'] and c['col_path'][-1] in STEEL,
                f'{c["evidence_id"]} 요율 칸을 확인할 수 없습니다.')
        kind = {'공구손료및경장비의기계경비': 'tool', '잡재료비': 'material'}.get(compact(c['row_path'][-1]))
        require(kind, f'{c["evidence_id"]} 요율 행이 공구손료·잡재료비가 아닙니다.')
        rates.setdefault(kind, {})[c['col_path'][-1]] = c
    require({k: set(v) for k, v in rates.items()} == {'tool': set(STEEL), 'material': set(STEEL)}, '[주]⑦ 요율표의 행·열이 원문과 다릅니다.')
    notes, role = {e['evidence_id']: e for e in ev if e['kind'] == 'note'}, {}
    for nid, e in notes.items():
        hit = [r for p, r in NOTES if p in e['text']]
        require(len(hit) == 1, f'{nid} 원문 주석을 처리 규칙 하나로 식별할 수 없습니다: {e["text"][:40]}')
        role[nid] = hit[0]
    require(sorted(role.values()) == sorted(r for _, r in NOTES), '9-1-2 원문 주석 구성이 검토한 원문과 다릅니다.')
    by = {r: [nid for nid, x in role.items() if x == r] for r in set(role.values())}
    remark = notes[by['remark'][0]]['text']
    simple = re.search(r'제품설치 품의 (\d+)%를 감한다', remark)
    complex_ = re.search(r'본 품의 (\d+)%를 가산한다', remark)
    require(simple and complex_, '비고의 단순 설치 감산·복잡 구조 가산 비율을 읽지 못했습니다.')
    conditions = [
        {'key': 'target_confirm', 'label': "작업 대상이 9-1-2 잡철물(철판·앵글·파이프 등 철재류를 활용한 잡철물의 현장 제작·설치, [주]①)에 해당합니까?",
         'options': ['해당', '해당 아님'], 'required': '해당', 'evidence_ids': by['scope']},
        {'key': 'analogy', 'label': '원문 잡철물 작업입니까? 그레이팅 등 다른 작업에 유사 적용한다면, 선택한 설치 유형과 유사 적용 근거를 감독자가 확인·승인했습니까? (자동 적용 안 함)',
         'options': ['원문 잡철물 또는 감독자 승인 유사 적용', '확인 필요'], 'required': '원문 잡철물 또는 감독자 승인 유사 적용', 'evidence_ids': by['scope'] + by['type']},
        {'key': 'special_member', 'label': '주문제작·공장가공 대형부재(강재거푸집 등)나 특수철물(조형물 등)이 아닙니까? (해당하면 [주]⑤ 별도 계상)',
         'options': ['해당 없음', '해당 또는 확인 필요'], 'required': '해당 없음', 'evidence_ids': by['special']},
    ]
    rid = by['remark'][0]
    adjustments = [
        {'key': 'simple_product', 'label': f'관로뚜껑·Sole Plate 등 용접·부속자재 연결 없이 기성제품을 단순 설치만 합니까? (제품 설치 품 {simple.group(1)}% 감)',
         'options': ['해당', '해당 없음'], 'when': '해당', 'type': 'labor_surcharge', 'percent': '-' + simple.group(1),
         'only_for': {'install_type': '제품 설치'}, 'conflicts': ['complex_member'], 'note_id': rid, 'evidence': remark},
        {'key': 'complex_member', 'label': f'트러스·원형·곡선 등 구조나 형태가 복잡하거나 절단·절곡·용접 개소가 과다합니까? ({complex_.group(1)}% 가산)',
         'options': ['해당', '해당 없음'], 'when': '해당', 'type': 'labor_surcharge', 'percent': complex_.group(1),
         'conflicts': ['simple_product'], 'note_id': rid, 'evidence': remark},
    ]
    rnote = by['rates'][0]

    def rate_rule(kind, name):
        return {'id': f'9-1-2-{kind}', 'kind': name, 'phases': ['install'], 'rate': None, 'note_id': rnote,
                'rate_by': {'key': 'steel', 'rates': {s: plain(D(rates[kind][s]['value']) / 100) for s in STEEL},
                            'cells': {s: rates[kind][s]['evidence_id'] for s in STEEL}},
                'evidence': notes[rnote]['text'] + ' ' + ' / '.join(f"{s} {rates[kind][s]['value']}%" for s in STEEL)}
    expenses = [rate_rule('tool', 'labor_cost_percentage'), rate_rule('material', 'material_labor_percentage')]
    used = {r['cell'] for line in lines for r in line['resources']} | {c['evidence_id'] for k in rates.values() for c in k.values()}
    by_id = {e['evidence_id']: e for e in ev}
    evidence = {i: {'kind': 'cell', 'pdf_page': by_id[i]['pdf_page'], 'value': by_id[i]['value'], 'unit': by_id[i]['unit'],
                    'row_path': by_id[i]['row_path'], 'col_path': by_id[i]['col_path']} for i in used}
    evidence.update({nid: {'kind': 'note', 'pdf_page': e['pdf_page'], 'text': e['text']} for nid, e in notes.items()})
    return {'schema': 'rule-payload-v1', 'rule_key': '기계설비:9-1-2', 'document_hash': digest, 'extractor': EXTRACTOR_VERSION,
            'excerpt_sha256': sec['excerpt_sha256'], 'spec_sha256': sha(spec), 'division': ev[0]['division'], 'chapter': ev[0]['chapter'],
            'code': '9-1-2', 'page': 757, 'title': sec['title'], 'pages': sorted({e['pdf_page'] for e in evidence.values()}),
            'calculation_type': 'per_unit', 'phases': ['install'], 'quantity': {'unit': 't', 'base_quantity': '1'}, 'mass_quantity': True,
            'selectors': selectors, 'unavailable': [], 'conditions': conditions, 'lines': lines, 'adjustments': adjustments, 'expenses': expenses,
            'includes': [], 'separate_review': [{'note_id': n, 'text': notes[n]['text']} for n in by['special'] + by['equipment']],
            'dispositions': {nid: {'remark': 'labor_surcharge', 'scope': 'applicability', 'type': 'info', 'special': 'separate_review',
                                   'equipment': 'separate_review', 'rates': 'labor_percentage'}[r] for nid, r in role.items()},
            'info_reasons': {nid: '설치 유형의 정의(선택 항목 설명)' for nid in by['type']}, 'unused_tables': {}, 'base_rule': None, 'evidence': evidence}
