"""Response and source-evidence validation (D49-D51).

format problems     -> 'analysis_failed' (nothing is stored as a draft)
only missing items  -> 'completeness_failed' (stored with the raw text, never cached or usable; TASK-003C)
other hard findings -> 'evidence_failed' (stored, never usable)
otherwise           -> 'review_required' (stored; a person must review)
A value is accepted only when the cited evidence ID exists in the registered document, was actually
sent, belongs to the judged standard, and its value, unit, row and column fit the claim and the task.
The same number found elsewhere in the source is not evidence.
"""
from __future__ import annotations
import re
from decimal import Decimal, InvalidOperation
from . import completeness
from .evidence import FULLWIDTH_NUMBER, compact, value_of
from .prompt import (OUTPUT_SCHEMA, STRUCTURED_OUTPUT_SCHEMA, STRUCTURED_PROMPT_VERSION,
                     REFERENCE_OUTPUT_SCHEMA, REFERENCE_PROMPT_VERSION, TABLE_RULES,
                     SEMANTIC_OUTPUT_SCHEMA, SEMANTIC_PROMPT_VERSION, COMPACT_PROMPT_VERSION, compact_schema)
from .rules import (classify_note, conditional_base_note, optional_analogy_target, label_range, covers,
                    is_size_header, note_limits, limit_key, FIXED_KINDS)

VALIDATOR_VERSION = 'validator-v5'
STRUCTURED_VALIDATOR_VERSION = 'validator-v6'
REFERENCE_VALIDATOR_VERSION = 'validator-v7'
SEMANTIC_VALIDATOR_VERSION = 'validator-v8'
COMPACT_VALIDATOR_VERSION = 'validator-v11'
NONE_WORDS = ('해당없음', '해당조건없음', '없음')
UNKNOWN_WORDS = ('확인필요', '미확인', '불명', '모름', '미정')
NUM = re.compile(r'(?<![\w.,])[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?')
DIAMETER = re.compile('[øØφΦ]')  # letters to \w: without this the number after them is invisible on both sides
CODE_OR_ID = re.compile(r'\d{1,2}-\d{1,2}-\d{1,2}(?::[a-z]\d+(?::[a-z]\d+(?::c\d+)?)?)?')


def _type_ok(obj, t):
    return {'boolean': type(obj) is bool, 'null': obj is None, 'string': isinstance(obj, str),
            'array': isinstance(obj, list), 'object': isinstance(obj, dict), 'integer': type(obj) is int,
            'number': type(obj) in (int, float)}[t]


def schema_errors(obj, schema, path='$'):
    errs = []
    t = schema.get('type')
    types = t if isinstance(t, list) else [t] if t else []
    if types and not any(_type_ok(obj, x) for x in types):
        return [f'{path}: expected {"|".join(types)}, got {type(obj).__name__}']
    if 'enum' in schema and obj not in schema['enum']:
        errs.append(f'{path}: value {obj!r} not allowed')
    if isinstance(obj, dict):
        for k in schema.get('required', []):
            if k not in obj:
                errs.append(f'{path}.{k}: missing')
        if schema.get('additionalProperties') is False:
            errs += [f'{path}.{k}: unexpected key' for k in obj if k not in schema.get('properties', {})]
        for k, sub in schema.get('properties', {}).items():
            if k in obj:
                errs += schema_errors(obj[k], sub, f'{path}.{k}')
    if isinstance(obj, list) and 'items' in schema:
        for i, v in enumerate(obj):
            errs += schema_errors(v, schema['items'], f'{path}[{i}]')
    return errs


def _num(s):
    try:
        value, _ = value_of(str(s))
        return format(Decimal(value).normalize(), 'f') if value is not None else None
    except (InvalidOperation, ValueError):
        return None


def numbers_in(text):
    text = DIAMETER.sub(' ', CODE_OR_ID.sub(' ', (text or '').translate(FULLWIDTH_NUMBER)))
    return {n for n in (_num(x) for x in NUM.findall(text)) if n is not None}


def evidence_numbers(e):
    parts = [e.get('value') or '', e.get('text') or '', ' '.join(e.get('row_path') or []), ' '.join(e.get('col_path') or []),
             e.get('unit_basis') or '']
    return numbers_in(' '.join(parts))


def _texts(item, keys):
    out = []
    for k in keys:
        v = item.get(k)
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            out += [x for x in v if isinstance(x, str)]
    return ' '.join(out)


def option_flags(opt):
    """(is 'none' option, is 'unknown' option)."""
    c = compact(opt)
    none = c == '없음' or any(w in c for w in ('해당없음', '해당조건없음'))
    unknown = any(w in c for w in UNKNOWN_WORDS)
    return none, unknown


def cell_context(e):
    return tuple(tuple(compact(label) for label in e[axis] or []) for axis in ('row_path', 'col_path'))


def selector_labels(cells, axis, options, allow_group):
    """Only a complete, uniform source axis can supply the proposed options."""
    paths = [e[axis] for e in cells]
    if not paths or not all(paths):
        return set()
    options = {compact(o) for o in options} - {'확인필요'}
    levels = [-1, *range(min(map(len, paths)))] if allow_group else [-1]
    for level in levels:
        if len(options) >= 2 and {compact(path[level]) for path in paths} == options:
            return options
    return set()


def validate(parsed, ctx):
    """ctx keys: document_hash, codes (supplied), primary, evidence {id: item}, sent_ids, task_text,
    size_mm (Decimal|None), local_findings (list), tables {code: [table records]}."""
    if ctx.get('prompt_version') == COMPACT_PROMPT_VERSION:
        return validate_compact(parsed, ctx)
    if ctx.get('prompt_version') == SEMANTIC_PROMPT_VERSION:
        return validate_semantics(parsed, ctx)
    reference = ctx.get('prompt_version') == REFERENCE_PROMPT_VERSION
    structured = reference or ctx.get('prompt_version') == STRUCTURED_PROMPT_VERSION
    schema = REFERENCE_OUTPUT_SCHEMA if reference else STRUCTURED_OUTPUT_SCHEMA if structured else OUTPUT_SCHEMA
    if (errs := schema_errors(parsed, schema)):
        return {'status': 'analysis_failed', 'format_problems': ['schema:' + e for e in errs[:30]], 'findings': []}
    if reference:
        # This is the review representation. The exact AI response is kept separately.
        parsed = {**parsed, 'rules': [{**r, 'values': []} for r in parsed['rules']]}
    F = []
    def hard(code, msg, item=None):
        F.append({'code': code, 'severity': 'hard', 'message': msg, 'item': item})
    def review(code, msg, item=None):
        F.append({'code': code, 'severity': 'review', 'message': msg, 'item': item})
    ev, codes, sent = ctx['evidence'], list(ctx['codes']), set(ctx['sent_ids'])
    task_nums = numbers_in(ctx.get('task_text', ''))
    size = ctx.get('size_mm')
    size_tables = {(c, t['table_no']) for c, ts in ctx.get('tables', {}).items() for t in ts
                   if is_size_header((t.get('header_paths') or {}).get('c1'))}

    def check_ids(ids, owner_codes, where):
        good = []
        for eid in ids:
            e = ev.get(eid)
            if e is None:
                hard('unknown_evidence_id', f'존재하지 않는 근거 ID {eid}', where)
            elif e['document_hash'] != ctx['document_hash']:
                hard('document_version_mismatch', f'{eid}는 등록 문서와 다른 버전의 근거', where)
            elif eid not in sent:
                hard('evidence_not_sent', f'{eid}는 이번 요청에 전송되지 않은 근거', where)
            elif reference and e['code'] not in codes:
                hard('evidence_code_mismatch', f'{eid}는 후보에 없는 품셈 근거', where)
            elif owner_codes is not None and e['code'] not in owner_codes:
                hard('evidence_code_mismatch', f'{eid}는 {e["code"]} 근거인데 {"/".join(owner_codes)} 항목에 인용', where)
            else:
                good.append(e)
        return good

    def check_numbers(text, cited, where):
        allowed = set(task_nums)
        for e in cited:
            allowed |= evidence_numbers(e)
        extra = sorted(numbers_in(text) - allowed, key=lambda s: Decimal(s))
        if extra:
            hard('number_without_evidence', f'인용 근거에 없는 숫자 {", ".join(extra)}', where)

    # 1. every supplied candidate judged exactly once (D51)
    judged = [j['code'] for j in parsed['candidate_judgments']]
    for c in codes:
        if judged.count(c) == 0:
            hard('candidate_missing', f'{c} 판정 누락', c)
        elif judged.count(c) > 1:
            hard('candidate_duplicate', f'{c} 중복 판정', c)
    for c in sorted(set(judged) - set(codes)):
        hard('candidate_unsupplied', f'전달하지 않은 코드 {c} 생성', c)
    out_of_range = {f['codes'][0] for f in ctx.get('local_findings', []) if f['code'] == 'size_out_of_range'}
    priority = [f for f in ctx.get('local_findings', []) if f['code'] == 'specific_standard_priority']
    fit = {j['code']: j['fit'] for j in parsed['candidate_judgments']}
    for j in parsed['candidate_judgments']:
        where = f"judgment {j['code']}"
        cited = check_ids(j['evidence_ids'], [j['code']], where)
        check_numbers(j['reason'], cited, where)
        if j['code'] in out_of_range and j['fit'] == '적합':
            hard('fit_contradicts_range', f'{j["code"]}는 요청 규격이 표 범위 밖인데 적합 판정', where)
    for f in priority:
        general, specific = f['codes'][0], f['codes'][1:]
        if fit.get(general) == '적합' and any(fit.get(s) in ('적합', '조건부') for s in specific):
            hard('general_over_specific', f'개별 품셈({", ".join(specific)})이 우선인데 {general}를 적합 판정', general)

    # 2. rules: kinds vs local reading of the cited notes, values vs cells and task conditions
    reported_conflicts = set()
    table_cells = {}
    if reference:
        for eid, e in ev.items():
            if e['kind'] == 'cell':
                table_cells.setdefault((e['code'], e['table_no']), {})[eid] = e
    definitions = set()
    for i, r in enumerate(parsed['rules']):
        where = f'rule[{i}] {r["kind"]} {r["code"]}'
        owners = None if r['kind'] == 'rule_conflict' else [r['code']]
        if r['code'] not in codes and r['kind'] != 'rule_conflict':
            hard('rule_code_unsupplied', f'전달하지 않은 코드 {r["code"]}의 규칙', where)
        cited = check_ids(r['evidence_ids'] + [v['evidence_id'] for v in r['values']], owners, where)
        if reference:
            if len(set(r['evidence_ids'])) != len(r['evidence_ids']):
                hard('duplicate_evidence_id', '같은 근거 ID를 한 규칙에 중복 인용함', where)
            cells = [e for e in cited if e['kind'] == 'cell']
            if r['kind'] in TABLE_RULES:
                tables = {(e['code'], e['table_no']) for e in cells}
                if len(tables) != 1 or len(cells) != len(cited):
                    hard('table_reference_scope', '표 규칙은 한 표의 셀 ID만 인용해야 함', where)
                else:
                    table = next(iter(tables))
                    if {e['evidence_id'] for e in cells} != set(table_cells[table]):
                        hard('incomplete_table_cells', '표 전체의 셀 ID가 연결되지 않음', where)
                    if table in definitions:
                        hard('duplicate_table_rule', '같은 표에 정의가 둘 이상임', where)
                    definitions.add(table)
                    source = next((t for t in ctx.get('tables', {}).get(table[0], []) if t['table_no'] == table[1]), {})
                    basis = compact(source.get('basis') or '')
                    expected = 'daily_crew' if re.fullmatch(r'\d*일(?:당)?', basis) else 'per_unit'
                    if not basis or r['kind'] != expected:
                        hard('table_basis_mismatch', '표 기준수량과 규칙 유형이 맞지 않음', where)
                r['values'] = [{k: e[k] for k in ('evidence_id', 'value', 'unit', 'row_path', 'col_path')} for e in cells]
            elif cells or not cited:
                hard('rule_note_required', '주석 규칙은 인용 가능한 주석 근거가 필요함', where)
        if r['kind'] == 'rule_conflict':
            reported_conflicts.add(frozenset(r['evidence_ids']))
        for e in cited:
            if e['kind'] != 'note' or r['kind'] == 'rule_conflict':
                continue
            k = classify_note(e['text'])
            if k['confident'] and k['kind'] != r['kind']:
                hard('rule_kind_mismatch', f'{e["evidence_id"]}는 {k["kind"]} 규정인데 {r["kind"]}로 분류', where)
        value_ids = [v['evidence_id'] for v in r['values']]
        if structured and len(set(value_ids)) != len(value_ids):
            hard('duplicate_cell_value', '한 규칙에서 같은 근거 셀 값을 중복 인용함', where)
        if structured and r['kind'] == 'per_unit':
            missing = sorted({e['evidence_id'] for e in cited if e['kind'] == 'cell'} - set(value_ids))
            if missing:
                hard('ambiguous_cell_context', f'값의 행·열 연결이 없는 근거: {", ".join(missing)}', where)
        for v in r['values']:
            e = ev.get(v['evidence_id'])
            if not e or e['kind'] != 'cell':
                if e:
                    hard('value_not_cell', f'{v["evidence_id"]}는 표 값이 아님', where)
                continue
            # Legacy responses claimed the value and its context independently of the ID.
            peers = [] if reference else [other for other in ev.values() if other['kind'] == 'cell'
                     and other['code'] == e['code'] and other['table_no'] == e['table_no']
                     and other['value'] == e['value'] and other['unit'] == e['unit']
                     and other['evidence_id'] != e['evidence_id']]
            if structured:
                expected = cell_context(e)
                if cell_context(v) != expected or any(cell_context(p) == expected for p in peers):
                    hard('ambiguous_cell_context', f'{e["evidence_id"]}의 행·열 표기가 원문과 다르거나 동일 값의 셀이 구별되지 않음', where)
            else:
                # Historical replay uses the original prose-based contract.
                claim = compact(r['description'] + ' ' + ctx.get('task_text', ''))
                for peer in peers:
                    for axis in ('row_path', 'col_path'):
                        labels = set(e[axis] or []) - set(peer[axis] or [])
                        if labels and not any(compact(label) in claim for label in labels):
                            hard('ambiguous_cell_context', '동일 값의 행·열 구분 근거 부족', where)
                            break
                    else:
                        continue
                    break
            if _num(v['value']) is None or _num(v['value']) != _num(e['value']):
                hard('value_mismatch', f'{v["evidence_id"]} 원문 값 {e["value"]} ≠ 인용 {v["value"]}', where)
            if e['unit'] is None and v['unit']:
                review('unit_unverifiable', f'{v["evidence_id"]} 원문 단위 없음(인용 {v["unit"]})', where)
            elif e['unit'] is not None and compact(v['unit'] or '') != compact(e['unit'] or ''):
                hard('unit_mismatch', f'{v["evidence_id"]} 원문 단위 {e["unit"]} ≠ 인용 {v["unit"]}', where)
            if e.get('table_status') != 'complete':
                hard('incomplete_table_value', f'{v["evidence_id"]}는 추출 불완전 표의 값', where)
            if e.get('calculation_status', 'ready') != 'ready':
                hard('cell_scope_or_unit_unverified', f'{v["evidence_id"]}의 단위 또는 병합 열 범위가 미확정', where)
            if not reference and size is not None and (e['code'], e['table_no']) in size_tables and e['row_path']:
                rng = label_range(e['row_path'][-1])
                if rng and not covers(rng, size):
                    hard('size_substitution', f'{v["evidence_id"]}는 규격 {e["row_path"][-1]} 행인데 작업 규격은 {format(size, "f")}mm', where)
        check_numbers(r['description'], cited, where)
        if re.search(r'(설치|해체)[^.]{0,20}물량[^.]{0,20}(동일|같)', r['description']):
            hard('quantity_equality_assumed', '설치·해체 물량을 같다고 가정', where)

    # 3. conditions and questions (one condition each, exclusive options, none/unknown kept apart)
    def check_options(opts, cited, where):
        """Option rules shared by conditions and questions (TASK-006D: conditions were not checked)."""
        if len({compact(o) for o in opts}) != len(opts):
            hard('duplicate_option', '중복 선택지', where)
        flags = [option_flags(o) for o in opts]
        if any(n and u for n, u in flags):
            hard('none_unknown_mixed', '"해당 없음"과 "확인 필요/미확인"을 한 선택지로 합침', where)
        if structured and not any(compact(o) == '확인필요' for o in opts):
            hard('unknown_option_missing', '별도 "확인 필요" 선택지 없음', where)
        if any(e['kind'] == 'note' and classify_note(e['text'])['kind'] == 'separate_cost' for e in cited) \
                and any('포함' in o and '별도' not in o for o in opts):
            hard('separate_cost_inclusion_option', '별도계상 항목을 기본 품에 포함하는 선택지', where)
        return flags

    asked = {}
    for q in parsed['questions']:
        asked.setdefault(q['condition_key'], []).append(q)
    conds, stated_limits = {}, {}
    for i, c in enumerate(parsed['conditions']):
        where = f'condition {c["key"]}'
        if c['key'] in conds:
            hard('condition_duplicate', f'조건 {c["key"]} 중복', where)
        conds[c['key']] = c
        cited = check_ids(c['evidence_ids'], codes, where)
        check_numbers(_texts(c, ['label', 'options']), cited, where)
        check_options(c['options'], cited, where)
        notes_ = [e for e in cited if e['kind'] == 'note']
        fixed = [e['evidence_id'] for e in notes_ if (k := classify_note(e['text']))['confident'] and k['kind'] in FIXED_KINDS]
        if fixed or c['effect'] == 'separate_cost':
            hard('fixed_rule_as_condition', f'원문이 정한 규정(포함 작업·별도계상·비율 {", ".join(fixed)})을 사용자 선택 조건으로 만듦', where)
        qs = asked.get(c['key'], [])
        if len(qs) != 1:
            hard('condition_question_count', f'조건 {c["key"]}의 질문 {len(qs)}개(조건마다 질문은 1개)', where)
        if reference and c['effect'] in ('row_select', 'column_select'):
            axis = 'row_path' if c['effect'] == 'row_select' else 'col_path'
            tables = {(e['code'], e['table_no']) for e in cited if e['kind'] == 'cell'}
            if len(tables) != 1 or any(e['kind'] != 'cell' for e in cited):
                hard('selector_reference_scope', '규격·구분 선택은 같은 표의 셀을 인용해야 함', where)
            else:
                table = next(iter(tables))
                options = {compact(o) for o in c['options']} - {'확인필요'}
                grouped = ctx.get('compact_projection', False) and axis == 'col_path'
                if ctx.get('compact_projection'):
                    matched = selector_labels(table_cells[table].values(), axis, options, grouped) and selector_labels(cited, axis, options, grouped)
                else:
                    labels, represented = ({compact(e[axis][-1]) for e in group if e[axis]}
                                           for group in (table_cells[table].values(), cited))
                    matched = len(labels) >= 2 and labels == represented == options
                if table[0] not in ctx['primary'] or not matched:
                    hard('selector_options_mismatch', '선택지와 인용 셀은 주 후보 표의 실제 행·열 구분 전체에 대응해야 함', where)
            if qs and (set(qs[0]['evidence_ids']) != set(c['evidence_ids'])
                       or {compact(o) for o in qs[0]['options']} != {compact(o) for o in c['options']}):
                hard('selector_question_mismatch', '선택 조건과 질문의 근거·선택지가 다름', where)
        elif reference and any(e['kind'] == 'cell' for e in cited):
            hard('table_condition_not_selector', '표의 셀을 적용 조건으로 인용하려면 행·열 선택을 명시해야 함', where)
        stated = note_limits(qs[0]['question'] if qs else c['label'])[0]
        if len(stated) > 1:
            hard('multiple_limits_in_one_condition', f'한 조건에 수치 범위 {len(stated)}개({", ".join(x["required"] for x in stated)}): 범위마다 조건을 나눔', where)
        source = [x for e in notes_ if not classify_note(e['text'])['confident'] for x in note_limits(e['text'])[0]]
        for x in stated:
            if limit_key(x) in {limit_key(y) for y in source}:
                stated_limits.setdefault(limit_key(x), []).append(c['key'])
                continue
            same = [y for y in source if y['unit'] == x['unit'] and sorted(v for _, v in y['bounds']) == sorted(v for _, v in x['bounds'])]
            if same:
                hard('limit_direction_mismatch', f"원문 '{same[0]['required']}'와 비교 방향이 다름: '{x['required']}'", where)
            else:
                hard('limit_not_in_source', f"인용한 적용 주석에 없는 범위 '{x['required']}'", where)
    for keys in stated_limits.values():
        if len(keys) > 1:
            hard('condition_duplicate_limit', f'같은 수치 범위를 조건 {", ".join(keys)}가 중복해 물음', '/'.join(keys))
    for q in parsed['questions']:
        where = f'question {q["id"]}'
        cited = check_ids(q['evidence_ids'], codes, where)
        check_numbers(_texts(q, ['question', 'options']), cited, where)
        cond = conds.get(q['condition_key'])
        if cond is None:
            hard('question_unknown_condition', f'정의되지 않은 조건 {q["condition_key"]}', where)
        opts = q['options']
        flags = check_options(opts, cited, where)
        if not structured and not any(u for _, u in flags):
            review('unknown_option_missing', '"확인 필요" 선택지 없음(로컬 질문 엔진이 추가)', where)
        if cond is not None:
            allowed = {compact(o) for o in cond['options']}
            stray = [o for o, (n, u) in zip(opts, flags) if compact(o) not in allowed and not n and not u]
            if stray:
                hard('question_mixes_conditions', f'조건 {q["condition_key"]}에 없는 선택지 {stray[:3]}', where)

    # 4. mandatory local items (TASK-003C); other locally detected risks stay visible for the reviewer
    missing = completeness.check(parsed, ctx, completeness.requirements(ctx))
    F += missing
    if reference:
        primary = {c for c in ctx['primary'] if fit.get(c) in ('적합', '조건부')}
        for table, cells in table_cells.items():
            if table[0] in primary and set(cells) & sent and table not in definitions:
                hard('incomplete_table_rule', f'{table[0]} 표 {table[1]} 규칙 누락')
        referenced = {eid for field in ('candidate_judgments', 'rules', 'conditions') for x in parsed[field]
                      for eid in x['evidence_ids']}
        applicable = {eid for c in parsed['conditions'] if c['effect'] == 'applicability'
                      for q in asked.get(c['key'], []) for eid in set(c['evidence_ids']) & set(q['evidence_ids'])}
        for eid, e in ev.items():
            if e['kind'] != 'note' or e['code'] not in primary or eid not in sent:
                continue
            if eid not in referenced:
                hard('incomplete_note_reference', f'{eid} 주석 해석 누락')
            if not classify_note(e['text'])['confident'] and ('기준' in e['text'] or note_limits(e['text'])[0]) and eid not in applicable:
                hard('incomplete_applicability', f'{eid} 적용 조건과 질문 누락')
    required = {f['item'] for f in missing if f['code'] == 'incomplete_conflict'}
    for f in ctx.get('local_findings', []):
        if f['code'] in completeness.CONFLICTS and '/'.join(f['codes']) not in required                 and not any(set(f['evidence_ids']) <= x for x in reported_conflicts):
            review('conflict_not_reported_by_ai', f'로컬 탐지 위험을 AI가 보고하지 않음: {f["message"]}', '/'.join(f['codes']))
    result = {'status': completeness.status_of(F), 'format_problems': [], 'findings': F}
    if reference:
        result['parsed'] = parsed
    return result


def validate_compact(raw, ctx):
    ctx = {**ctx, 'compact_projection': True}
    sent = set(ctx['sent_ids'])
    notes = {eid: e for eid, e in ctx['evidence'].items() if eid in sent and e['kind'] == 'note'}
    errors = schema_errors(raw, compact_schema(ctx['codes'], notes))
    if errors:
        return {'status': 'analysis_failed', 'findings': [], 'format_problems': ['schema:' + e for e in errors[:30]]}
    findings, rules, conditions, questions = [], [], [], []
    cited_by_code = {c: [] for c in ctx['codes']}

    def fail(code, item, message, origin=None):
        findings.append(dict(code=code, item=item, message=message, severity='hard', origin=origin))

    def question(key, effect, options, ids):
        conditions.append(dict(key=key, effect=effect, options=options, evidence_ids=ids))
        questions.append(dict(id='q'+key, condition_key=key, options=options, evidence_ids=ids))

    seen = set()
    for note in raw['notes']:
        eid, kind = note['id'], note['kind']
        e = notes.get(eid)
        if not e or e['document_hash'] != ctx['document_hash'] or e['code'] not in cited_by_code:
            fail('invalid_note_reference', eid, '전송한 현재 문서·후보 주석을 확인할 수 없습니다.')
            continue
        if eid in seen:
            fail('duplicate_note', eid, '같은 주석의 판정이 중복되었습니다.')
            continue
        seen.add(eid)
        cited_by_code[e['code']].append(eid)
        source = compact(e['text'])
        if kind == 'labor_cost_percentage' and re.search(r'(?:잡재료|소모재료)[^.]*%로계상', source):
            fail('ai_semantic_mismatch', eid, '잡재료·소모재료 비용 규정을 공구·기계경비율 유형으로 분류했습니다.', 'ai')
        if kind == 'included_work' and re.search(r'설치하는경우[^.]*\d(?:\.\d+)?인/\d+본당을계상', source):
            fail('ai_semantic_mismatch', eid, '조건에 따라 별도로 계상하는 인력을 기본 포함 작업으로 분류했습니다.', 'ai')
        if kind == 'manual':
            fail('semantic_manual_review', eid, 'AI가 직접 검토를 요청했습니다. 이 원문을 어떻게 적용할지 확인하세요.', 'supervisor')
        elif kind == 'applicability' and e['code'] in ctx['primary']:
            if 'basis' in note or 'direction' in note:
                fail('semantic_scope_conflict', eid, '적용 조건에 산정 기초나 증감 방향을 연결할 수 없습니다.')
            question(str(len(conditions)+1), kind, ['해당', '해당 아님', '확인 필요'], [eid])
        else:
            rules.append({**{k: note[k] for k in ('kind', 'basis', 'direction') if k in note},
                          'code': e['code'], 'evidence_ids': [eid]})
    for eid, e in notes.items():
        if e['code'] in ctx['primary'] and eid not in seen:
            fail('incomplete_note_reference', eid, '주 후보의 필수 주석 판정이 없습니다.')

    fits = {j['code']: j['fit'] for j in raw['candidate_judgments']}
    needs = completeness.requirements(ctx)['questions']
    for code in ctx['primary']:
        if fits.get(code) not in ('적합', '조건부'):
            fail('semantic_manual_review', code, '주 후보의 적용이 확정되지 않아 원문에서 직접 검토해야 합니다.')
            continue
        tables = [t for t in ctx['tables'].get(code, []) if t['status'] != 'text_only']
        if len(tables) != 1:
            fail('source_structure_review', code, '사용할 표와 이어지는 표 또는 부속 자료의 관계를 원문에서 확인하세요.', 'structure')
        for table in tables:
            cells = [e for e in ctx['evidence'].values()
                     if e['kind'] == 'cell' and e['code'] == code and e['table_no'] == table['table_no']]
            ids = [e['evidence_id'] for e in cells]
            if table['status'] != 'complete' or not ids or not set(ids) <= sent:
                fail('source_table_incomplete', f'{code}:t{table["table_no"]}',
                     '표의 행·열·단위와 빠진 값을 원문에서 확인하세요. 현재 추출로는 계산이 보류됩니다.', 'source')
                continue
            kind = 'daily_crew' if re.fullmatch(r'\d*일(?:당)?', compact(table.get('basis') or '')) else 'per_unit'
            if kind == 'daily_crew':
                fail('source_structure_review', f'{code}:t{table["table_no"]}',
                     '일일 작업조의 설치·해체 행, 직종·장비, 시공량 열과 단위를 원문에서 확인하세요.', 'structure')
            rules.append(dict(kind=kind, code=code, evidence_ids=ids))
            for need in needs:
                if need['code'] != code:
                    continue
                for axis, effect, prefix in [('col_path', 'column_select', 'variant:'), ('row_path', 'row_select', 'size:')]:
                    options = need['options']
                    if (need['key'] in (f'{prefix}{code}', f'{prefix}{code}:t{table["table_no"]}')
                            and selector_labels(cells, axis, options, axis == 'col_path')):
                        question(str(len(conditions)+1), effect, options, ids)
    adapted = dict(candidate_judgments=[{**j, 'evidence_ids': cited_by_code[j['code']]} for j in raw['candidate_judgments']],
                   rules=rules, conditions=conditions, questions=questions, auto_apply=False, hold_reasons=[], unknowns=[])
    result = validate_semantics(adapted, ctx)
    result['findings'] += findings
    origins = {'cell_scope_or_unit_unverified': 'source', 'incomplete_table_value': 'source',
               'table_basis_mismatch': 'source', 'incomplete_question': 'local',
               'incomplete_condition': 'local', 'incomplete_applicability': 'local',
               'incomplete_conflict': 'supervisor', 'semantic_manual_review': 'supervisor',
               'semantic_basis_or_direction': 'supervisor', 'rule_kind_mismatch': 'ai',
               'incomplete_note_reference': 'ai', 'invalid_note_reference': 'ai', 'duplicate_note': 'ai'}
    for finding in result['findings']:
        if finding['severity'] == 'hard' and not finding.get('origin'):
            finding['origin'] = origins.get(finding['code'], 'validation')
            if finding['code'] == 'incomplete_note_reference':
                note = notes.get(finding.get('item'))
                finding['origin'] = ('validation' if note is None else
                                     'ai' if re.search(r'[가-힣A-Za-z0-9]', note['text']) else 'source')
    if findings and result['status'] != 'analysis_failed':
        result['status'] = completeness.status_of(result['findings'])
    return result


def source_requirement(text):
    return f'다음 원문 적용 조건을 모두 충족합니까? {text}'


def validate_semantics(raw, ctx):
    """Project a typed AI proposal into the legacy evidence validator using only local wording."""
    if errs := schema_errors(raw, SEMANTIC_OUTPUT_SCHEMA):
        return {'status': 'analysis_failed', 'format_problems': ['schema:' + e for e in errs[:30]], 'findings': []}
    findings, rules, conditions, questions, display = [], [], [], [], {}
    evidence = ctx['evidence']

    def issue(code, item, text):
        findings.append({'code': code, 'item': item, 'severity': 'hard', 'message': text})

    def difference(code, item, text, origin=None):
        # TASK-016G: a recorded, visible difference between the AI answer and local source facts. Never silent, never hard.
        findings.append({'code': code, 'item': item, 'severity': 'review', 'message': text,
                         **({'origin': origin} if origin else {})})

    def valid_notes(ids):
        return [evidence[eid] for eid in ids if eid in evidence and evidence[eid]['kind'] == 'note']

    if raw['unknowns'] or raw['hold_reasons']:
        issue('semantic_manual_review', None, 'AI가 미확정 또는 보류로 보고한 항목은 원문에서 직접 확인하세요.')
    applicability_ids = {eid for c in raw['conditions'] if c['effect'] == 'applicability' for eid in c['evidence_ids']}
    for r in raw['rules']:
        kind = r['kind']
        notes = valid_notes(r['evidence_ids'])
        rule = {'kind': kind if kind != 'excluded_work' else 'applicability', 'code': r['code'],
                'evidence_ids': r['evidence_ids'], 'description': ''}
        if (ctx.get('compact_projection') and len(notes) == len(r['evidence_ids']) == 1
                and notes[0]['code'] in ctx['primary']):
            note = notes[0]
            eid = note['evidence_id']
            if kind == 'labor_surcharge' and conditional_base_note(note['text'], [
                    e for e in valid_notes(applicability_ids) if e['code'] == note['code']
                    and e['document_hash'] == ctx['document_hash'] and e['evidence_id'] in ctx['sent_ids']]):
                if r.get('basis') not in (None, 'labor_quantity') or r.get('direction') != 'increase':
                    issue('semantic_basis_or_direction', eid, '조건부 가산의 방향 또는 제안한 산정 기초를 다시 확인하세요.')
                difference('conditional_basis_unverified', eid,
                           '원문의 가산 조건은 확인했습니다. 산정 기초와 대상 직종은 감독자 확인이 필요합니다. 가산 없는 기본품만 작성할 수 있습니다.',
                           'supervisor')
                rules.append(rule)
                continue
            if kind == 'related_standard' and optional_analogy_target(note['text']):
                if 'basis' in r or 'direction' in r:
                    issue('semantic_basis_or_direction', eid, '준용 가능 주석에서 산정 기초나 증감 방향을 확인할 수 없습니다.')
                difference('optional_analogy_scope', eid,
                           '원문은 다른 작업에 준용할 수 있다고 명시합니다. 기본 작업과 준용 대상의 적용 범위를 확인하세요.',
                           'supervisor')
                rules.append(rule)
                continue
        expected_basis = expected_direction = None
        for note in notes:
            source = classify_note(note['text'])
            # Mixed, negated or unclassified clauses are left to the original-PDF workflow.
            phrase = compact(note['text'])
            direct_quantity = re.fullmatch(
                r'(?:\[주\])?[①-⑳]?(?:본)?(?:노무공량|공량|인력품)(?:의|을|에)?\d+(?:\.\d+)?%(?:를|을)?'
                r'(할증|가산|감산|증가|감소)(?:한다|계상한다)?[.]?', phrase)
            if direct_quantity:
                if kind != 'labor_surcharge':
                    issue('semantic_scope_conflict', note['evidence_id'], '공량 증감과 다른 규칙 유형이 제안됐습니다.')
                expected_basis = 'labor_quantity'
                expected_direction = 'increase' if direct_quantity[1] in ('할증', '가산', '증가') else 'decrease'
                issue('semantic_manual_review', note['evidence_id'], '공량 조정은 계산 조건을 원문에서 직접 작성해야 합니다.')
                continue
            excluded = bool(re.search(r'제외|적용하지않|포함하지않', phrase))
            if excluded and kind in ('included_work', 'applicability'):
                issue('semantic_scope_conflict', note['evidence_id'], '제외·부정 문구가 포함 작업 또는 적용 조건으로 제안됨')
            if not source['confident'] or excluded:
                issue('semantic_manual_review', note['evidence_id'], '주석의 의미 또는 계산 처리를 원문으로 직접 검토해야 합니다.')
            elif source['kind'] == kind == 'labor_cost_percentage':
                expected_basis = 'labor_cost'
                if re.search(r'재료비|직접경비|총공사비|인력품.{0,18}(?:제외|아닌)', phrase):
                    issue('semantic_manual_review', note['evidence_id'], '복수 또는 부정 산정 기초를 직접 검토해야 합니다.')
            elif source['kind'] == kind == 'multiply_daily_output':
                expected_basis = 'daily_output'
                expected_direction = {'증': 'increase', '감': 'decrease'}[source['direction']]
                if len(re.findall(r'\d+(?:\.\d+)?%', phrase)) != 1 or re.search(r'하지않|아닌|않는|미적용|또는', phrase):
                    issue('semantic_manual_review', note['evidence_id'], '복합 또는 부정 증감 규정을 직접 검토해야 합니다.')
        if kind == 'excluded_work':
            issue('semantic_manual_review', r['code'], '제외 범위는 원문에서 확인한 뒤 직접 작성해야 합니다.')
        if r.get('basis') != expected_basis or r.get('direction') != expected_direction:
            # The program derives basis/direction from the source. An extra value where the source defines none is irrelevant
            # to the calculation: record the difference and ignore it. A missing or different required value stays blocking.
            if (r.get('basis') == expected_basis and expected_direction is None and 'direction' in r):
                difference('ai_difference_ignored_direction', r['code'],
                           f'AI가 원문에 없는 증감 방향({r["direction"]})을 보냈습니다. 계산에는 사용하지 않고 원문 기준을 적용합니다.')
                r.pop('direction')
            else:
                location = notes[0]['evidence_id'] if ctx.get('compact_projection') and len(notes) == 1 else r['code']
                issue('semantic_basis_or_direction', location, '산정 기초 또는 증감 방향이 로컬 원문과 일치하지 않습니다.')
        rules.append(rule)

    scopes = set()
    for c in raw['conditions']:
        effect, key, ids = c['effect'], c['key'], c['evidence_ids']
        if effect == 'applicability':
            notes = valid_notes(ids)
            if len(ids) != 1 or len(notes) != 1 or notes[0]['code'] not in ctx['primary']:
                issue('semantic_scope_source', key, '적용 조건은 주 후보 원문 주석 하나를 인용해야 합니다.')
            else:
                note = notes[0]
                if note['evidence_id'] in scopes:
                    issue('semantic_scope_source', key, '같은 적용 조건이 중복 요청됐습니다.')
                scopes.add(note['evidence_id'])
                limits, unreadable = note_limits(note['text'])
                if limits or unreadable or re.search(r'제외|적용하지않|포함하지않|않는경우', compact(note['text'])):
                    issue('semantic_manual_review', key, '수치·제외·부정 적용 범위는 원문에서 직접 작성하세요.')
                display[key] = source_requirement(note['text'])
            if set(c['options']) != {'해당', '해당 아님', '확인 필요'}:
                issue('semantic_scope_options', key, '적용 조건의 답은 해당·해당 아님·확인 필요로 고정됩니다.')
        elif effect not in ('row_select', 'column_select'):
            issue('semantic_manual_review', key, '표 선택과 원문 적용 외의 조건은 직접 작성하세요.')
        conditions.append({**c, 'label': '원문 적용 조건' if effect == 'applicability' else '표 구분·규격'})
    for q in raw['questions']:
        c = next((c for c in conditions if c['key'] == q['condition_key']), None)
        if c and (set(q['options']) != set(c['options']) or set(q['evidence_ids']) != set(c['evidence_ids'])):
            issue('semantic_question_scope', q['id'], '조건과 질문의 근거·선택지가 달라졌습니다.')
        questions.append({**q, 'question': c['label'] + '을 확인하세요.' if c else '조건 확인'})
    judgments = [{**j, 'reason': ''} for j in raw['candidate_judgments']]
    for j in judgments:
        if j['fit'] == '적합' and any(evidence[eid]['code'] == j['code'] for eid in scopes):
            difference('ai_difference_fit', j['code'],
                       'AI는 "적합"으로 판정했지만 감독자가 확인할 적용 조건이 남아 있어 "조건부"로 바꿔 표시합니다. 자동 적합 처리하지 않고 조건을 질문합니다.')
            j['fit'] = '조건부'
    result = validate({**raw, 'candidate_judgments': judgments, 'rules': rules,
                       'conditions': conditions, 'questions': questions},
                      {**ctx, 'prompt_version': REFERENCE_PROMPT_VERSION})
    if 'parsed' not in result:
        return result
    result['findings'] += findings
    result['status'] = completeness.status_of(result['findings'])
    parsed = result['parsed']
    parsed['source_locked'] = True
    for c in parsed['conditions']:
        c['label'] = display.get(c['key'], c['label'])
    for q in parsed['questions']:
        q['question'] = display.get(q['condition_key'], q['question'])
    for rule, proposal in zip(parsed['rules'], raw['rules']):
        rule['kind'] = proposal['kind']
        terms = {'labor_cost': '인력품', 'material_cost': '재료비', 'expense_cost': '경비', 'labor_quantity': '공량',
                 'daily_output': '시공량', 'increase': '증가', 'decrease': '감소'}
        rule['description'] = ' · '.join(terms[proposal[k]] for k in ('basis', 'direction') if k in proposal)
        if any(f['code'] == 'conditional_basis_unverified' and f['item'] in rule['evidence_ids'] for f in findings):
            rule['description'] = 'AI 제안 · ' + rule['description'] + ' · 가산 기초 미확인'
    return result
