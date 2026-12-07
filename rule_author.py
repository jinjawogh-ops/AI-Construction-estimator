"""Build editable rule definitions from the registered PDF and validated, page-bound AI evidence."""
import re
from ai_assist import repository as repo
from ai_assist.evidence import compact
from ai_assist.rules import (classify_note, conditional_base_note, optional_analogy_target,
                            is_size_header, label_range, note_limits, limit_key)
from ai_assist.validator import source_requirement
from standard_rules import PDF_HASH, combined_coating_note, parse_basis, require
from labor_engine import read_version


def checked_analysis(con, draft_id, page, code, validator_version):
    draft = repo.draft(con, draft_id)
    require(draft and draft['document_hash'] == PDF_HASH, '현재 문서의 AI 초안이 없습니다.')
    v = repo.latest_validation(con, draft_id)
    require(v and v['validator_version'] == validator_version and v['status'] == 'review_required',
            '원문 근거·완전성 검증을 통과해야 정의를 생성할 수 있습니다.')
    data = draft['payload']
    require(data['section_pages'].get(code) == page, '분석한 원문 쪽·품셈과 다릅니다.')
    parsed = data['parsed']
    require(not parsed['hold_reasons'] and not any(f.get('code') == 'size_out_of_range' for f in v['local_findings']),
            '적용 보류 또는 규격 범위 초과입니다.')
    require(any(j['code'] == code and j['fit'] in ('적합', '조건부') and j['evidence_ids']
                for j in parsed['candidate_judgments']), '근거가 있는 적용 후보를 선택하세요.')
    return parsed


def editor(ai, con, data):
    code, page = data.get('code'), data.get('page')
    require(type(page) is int and 1 <= page <= 982 and isinstance(code, str)
            and re.fullmatch(r'\d{1,2}-\d{1,2}-\d{1,2}', code), '쪽과 품셈 번호를 확인하세요.')
    query = data.get('query')
    require(isinstance(query, str) and 0 < len(query) <= 300 and
            any(x['code'] == code and x['page'] == page for x in ai.search(query)), '검색 결과의 품셈을 선택하세요.')
    return source_definition(ai, con, page, code, data.get('draft_id'))


def source_definition(ai, con, page, code, draft_id):
    parsed = checked_analysis(con, draft_id, page, code, ai.validator_version) if draft_id is not None else None
    sec, ev = ai.section(con, page, code)
    require(ev and ev[0]['division'], '원문 부문과 근거를 확인할 수 없습니다.')
    tables = [t for t in sec['tables'] if t['status'] != 'text_only']
    cells = [e for e in ev if e['kind'] == 'cell']
    notes = [e for e in ev if e['kind'] == 'note']
    spec = {'spec': 'rule-spec-v1', 'division': ev[0]['division'].removesuffix('부문'), 'page': page, 'code': code,
            'calculation_type': 'per_unit', 'phase': '', 'roles': [], 'selectors': [], 'conditions': [], 'notes': {}}
    title = sec['title'].split('(')[0].strip()
    if title.endswith('설치') and not any(word in title for word in ('해체', '철거', '이설')):
        spec['phase'] = 'install'
    elif title.endswith(('해체', '철거')) and not any(word in title for word in ('설치', '이설')):
        spec['phase'] = 'remove'
    problems = []
    if len(tables) == 1 and tables[0]['status'] == 'complete':
        spec['table'] = tables[0]['table_no']
        try:
            unit, _ = parse_basis(tables[0]['basis'])
            if unit == '일':
                spec['calculation_type'] = 'daily_crew'
                spec['phase'] = ''
                problems.append('어느 행이 설치·해체 작업조인가요? 직종·장비, 일일 시공량 열과 단위를 원문에서 연결하세요.')
        except ValueError as ex:
            problems.append(str(ex))
    else:
        problems.append('어느 표를 적용합니까? 표 추출이 불완전하거나 복수 표의 관계가 확인되지 않으면 계산이 보류됩니다.')
    from equipment_profiles import FAMILIES
    wages = {compact(rate['name']) for row in con.execute('SELECT * FROM wage_versions') for rate in read_version(row)['rates']}
    equipment = {}
    for key, family in FAMILIES.items():
        for name in {family[0], family[0].split('(')[0], family[5]}:
            equipment.setdefault(compact(name), []).append(key)
    units = {}
    for e in cells:
        for label in (*e['row_path'], *e['col_path']):
            units.setdefault(label, set()).add(e['unit'])
    labels = {}
    for label, found in units.items():
        name = compact(label)
        labor_name = name.removesuffix('(인)')
        if re.search(r'공구손료|기계경비|잡재료비', name):
            labels[label] = {'kind': 'cost', 'basis': '원문의 비용 산정 기준'}
        elif '인' in found and (labor_name in wages or re.fullmatch(r'[가-힣]+(?:공|인부)', labor_name)):
            labels[label] = {'kind': 'labor', 'match': labor_name,
                             'basis': '등록 노임 직종명 일치' if labor_name in wages else '원문 직종명과 인 단위'}
            entry = {'match': labor_name, 'kind': 'labor'}
            if entry not in spec['roles']:
                spec['roles'].append(entry)
        elif name in equipment and found.intersection({'대', '대·일', 'hr', '시간'}):
            labels[label] = {'kind': 'equipment', 'basis': '장비 자료 분류 ' + ', '.join(equipment[name])}
        elif re.fullmatch(r'(수량|단위)(\([^)]*\))?', name):
            labels[label] = {'kind': 'other', 'basis': '원문 표 머리글'}
        elif re.search(r'규격|재질|철재|제작|설치|해체|구분|구경|mm|㎜|높이|^[øφ\d]', name) or any(label in e['row_path'] for e in cells):
            labels[label] = {'kind': 'condition', 'basis': '원문 행·열의 적용 구분'}
        else:
            labels[label] = {'kind': '', 'basis': '원문의 문맥 확인 필요'}
    excluded_rows = []
    if len(tables) == 1 and spec.get('table') and spec['calculation_type'] == 'per_unit' and cells:
        t = tables[0]
        if any(is_size_header(t['header_paths'].get(col)) for col, role in t['roles'].items() if role == 'label') and all(
                e['row_path'] and label_range(e['row_path'][-1]) for e in cells):
            spec['selectors'] = [{'key': 'size_mm', 'kind': 'size', 'label': '규격(mm)'}]
            rows = {}
            for e in cells:
                rows.setdefault(e['row_path'][-1], []).append(e)
            roles = {r['match'] for r in spec['roles']}
            if len(roles) > 1 and all(e['unit'] == '인' and e.get('calculation_status') == 'ready' for e in cells):
                counts = {row: [meta['match'] for e in values for label in e['row_path'] + e['col_path']
                                if (meta := labels[label])['kind'] == 'labor'] for row, values in rows.items()}
                complete = [row for row, found in counts.items() if len(found) == len(roles) and set(found) == roles]
                excluded_rows = [row for row, found in counts.items() if len(found) < len(roles) and len(found) == len(set(found))]
                if complete and excluded_rows and len(complete) + len(excluded_rows) == len(rows):
                    spec['row_scope'] = complete
                else:
                    excluded_rows = []
        elif parsed:
            choices = [c for c in parsed['conditions'] if c['effect'] == 'column_select'
                       and set(c['evidence_ids']) <= {e['evidence_id'] for e in cells}]
            if len(choices) == 1:
                spec['selectors'] = [{'key': 'variant', 'kind': 'choice', 'label': '원문 구분·재질',
                                      'values': [o for o in choices[0]['options'] if o != '확인 필요']}]
    limit_info = {}
    for e in notes:
        n, eid = e['evidence_id'].rsplit(':n', 1)[1], e['evidence_id']
        kind = classify_note(e['text'])['kind']
        limits, unreadable = note_limits(e['text'])
        suggested = {'separate_cost': 'separate_review', 'labor_cost_percentage': 'labor_percentage', 'included_work': 'includes'}.get(kind)
        if combined_coating_note(spec,e['text']):
            suggested='combined_cost_hold'
        if not suggested and spec['calculation_type'] == 'per_unit':
            if conditional_base_note(e['text'], notes):
                suggested = 'base_only'
            elif optional_analogy_target(e['text']):
                suggested = 'optional_analogy'
        if not suggested and re.search(r'준용하여\s*적용할 수 있다', e['text']):
            suggested = 'separate_review'
        if not suggested and '포함' in e['text'] and not limits:
            suggested = 'includes'
        if not suggested and ('기준' in e['text'] or limits):
            suggested = 'applicability'
        spec['notes'][n] = suggested or ''
        if suggested != 'applicability':
            continue
        if parsed and parsed.get('source_locked'):
            spec['conditions'].append({'key': f'scope_{n}', 'label': source_requirement(e['text']), 'notes': [int(n)],
                                       'options': ['해당', '해당 아님'], 'required': '해당'})
            continue
        if unreadable:
            problems.append(f'{eid} 수치 범위 해석 불가({", ".join(unreadable)}): 조건을 완전히 표현할 수 없음')
        keys = {c['key'] for c in parsed['conditions'] if eid in c['evidence_ids']} if parsed else set()
        asked = [q for q in parsed['questions'] if eid in q['evidence_ids'] or q['condition_key'] in keys] if parsed else []
        # TASK-006D: every range is its own condition (all must hold). The label is the validated AI question for
        # exactly that range, or, without AI, the source wording; a range with no single matching question holds.
        for i, x in enumerate(limits, 1):
            label = f"{x['subject']} (원문 {x['required']})"
            if parsed:
                hit = [q['question'] for q in asked if [limit_key(y) for y in note_limits(q['question'])[0]] == [limit_key(x)]]
                if len(hit) != 1:
                    problems.append(f"{eid} '{x['required']}' 조건 {'누락' if not hit else '중복'}")
                label = hit[0] if hit else label
            key = f'limit_{n}_{i}'
            spec['conditions'].append({'key': key, 'label': label, 'notes': [int(n)], 'limit': x['text']})
            limit_info[key] = {'required': x['required'], 'unit': x['unit'], 'evidence_id': eid}
        plain = [q['question'] for q in asked if not note_limits(q['question'])[0]] if parsed else ([] if limits else [e['text'] + ' 해당합니까?'])
        for j, label in enumerate(plain):
            spec['conditions'].append({'key': f'scope_{n}' + (f'_{j + 1}' if j else ''), 'label': label,
                                       'options': ['해당', '해당 아님'], 'required': '해당', 'notes': [int(n)]})
    if parsed:
        local_cells = {e['evidence_id'] for e in cells}
        table_refs = {eid for r in parsed['rules'] if r['kind'] == 'per_unit' and r['code'] == code
                      for eid in r['evidence_ids'] + [v['evidence_id'] for v in r['values']]}
        if not local_cells or not local_cells <= table_refs:
            problems.append('단위당 품 표의 행·열이 AI 판단에 모두 연결되지 않았습니다.')
        references = {eid for field in ('candidate_judgments', 'rules', 'conditions', 'questions')
                      for x in parsed[field] for eid in x['evidence_ids']}
        for e in notes:
            eid = e['evidence_id']
            if eid not in references:
                problems.append(eid + ' 주석 해석 누락')
            if spec['notes'][eid.rsplit(':n', 1)[1]] == 'applicability' and not any(
                    eid in q['evidence_ids'] for q in parsed['questions']):
                problems.append(eid + ' 적용 조건 질문 누락')
        if parsed['unknowns']:
            problems.append('AI 응답에 미해결 항목이 있습니다.')
        require(not problems, ' '.join(problems))
    return {'spec': spec, 'title': sec['title'], 'tables': tables, 'cells': cells, 'notes': notes, 'labels': labels,
            'excluded_rows': excluded_rows,
            'problems': problems, 'analysis': parsed, 'draft_id': draft_id, 'limits': limit_info}
