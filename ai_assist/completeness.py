"""Mandatory local review items (TASK-003C), derived only from registered source evidence.

The same items serve two purposes: they are shown to the user whether or not any AI is used, and an AI
response that leaves out one that applies is incomplete (never cached, never approvable). Empty arrays
are not a failure by themselves; only a missing item that this task actually needs is.
"""
from __future__ import annotations
import re
from .evidence import compact
from .rules import classify_note, size_rows, note_limits, limit_key

from work_intent import classify
RANGE_WORDS = ('범위', '초과', '최대', '외삽')
CONFLICTS = ('tool_cost_double_count_risk', 'included_work_overlap')
COST_KINDS = ('labor_cost_percentage', 'separate_cost', 'multiply_daily_output', 'included_work')
ROLE = re.compile(r'\(인\)$|공$|인부$|장비$')
UNKNOWN = '확인 필요'


def _notes(ctx, code):
    return [e for e in ctx['evidence'].values() if e['kind'] == 'note' and e['code'] == code]


def _variant_labels(table, omit_quantity_headers=False):
    """First header level of the value columns that offers a real choice (type, material, height band)."""
    paths = [table['header_paths'][c] for c, role in (table.get('roles') or {}).items() if role == 'value']
    for level in range(max((len(p) for p in paths), default=0)):
        labels = []
        for p in paths:
            if len(p) > level and p[level] not in labels and not ROLE.search(compact(p[level])) and not (
                    omit_quantity_headers and re.fullmatch(r'(수량|시공량|도장면적)(\([^)]*\))?', compact(p[level]))):
                labels.append(p[level])
        if len(labels) >= 2:
            return labels
    return []


def _mentions(blob, label):
    return compact(label) in blob or any(len(part) >= 4 and compact(part) in blob for part in label.split())


def requirements(ctx):
    """{'holds', 'conflicts', 'rules', 'questions'} for ctx (evidence, codes, primary, local_findings, tables).
    'local_task' is the user's own wording: it never leaves this PC, so values the user already stated
    (even ones the outbound text drops) are not asked again."""
    task = compact(ctx.get('local_task') or ctx.get('task_text', ''))
    removal = classify(task) in ('remove', 'both', 'ambiguous')
    primary = ctx.get('primary', [])
    holds, conflicts, rules, questions, linked, limits = [], [], [], [], [], []
    for f in ctx.get('local_findings', []):
        if f['code'] == 'size_out_of_range':
            holds.append({'kind': 'range', 'code': f['codes'][0], 'message': f['message']})
        elif f['code'] == 'removal_ratio_base_missing' and removal:
            holds.append({'kind': 'removal_base', 'code': f['codes'][1], 'message': f['message']})
        elif f['code'] in CONFLICTS:
            conflicts.append(f)
        elif f['code'] == 'removal_ratio_link' and removal and f['codes'][1] in primary:
            # The registered text names this primary standard: the ratio applies whatever the AI judged.
            rules.append({'kind': 'removal_ratio', 'code': f['codes'][0], 'evidence_id': f['evidence_ids'][0], 'always': True})
            linked.append(f['codes'][0])
    for p in primary:
        for e in _notes(ctx, p):
            k = classify_note(e['text'])
            if k['confident'] and k['kind'] in COST_KINDS:
                rules.append({'kind': k['kind'], 'code': p, 'evidence_id': e['evidence_id']})
            if not k['confident']:  # TASK-006D: every numeric range of an applicability note is its own condition
                limits += [{'code': p, 'evidence_id': e['evidence_id'], 'limit': x} for x in note_limits(e['text'])[0]]

    def ask(key, code, label, options, needles, evidence_ids):
        if not any(q['key'] == key for q in questions):
            questions.append({'key': key, 'code': code, 'label': label, 'options': options + [UNKNOWN],
                              'needles': needles, 'evidence_ids': evidence_ids})

    for p in primary:
        tables = [t for t in ctx.get('tables', {}).get(p, []) if t.get('status') == 'complete']
        cells = [e for e in ctx['evidence'].values() if e['kind'] == 'cell' and e['code'] == p]
        for t in tables:
            labels = _variant_labels(t, ctx.get('compact_projection', False))
            if labels and not any(compact(x) in task for x in labels):
                ids = [e['evidence_id'] for e in cells if e['table_no'] == t['table_no']][:2]
                key = f'variant:{p}:t{t["table_no"]}' if ctx.get('compact_projection') else f'variant:{p}'
                ask(key, p, f'{p} 표에서 적용할 구분(' + ' / '.join(labels) + ')', list(labels),
                    {'variant': labels}, ids)
        sizes = size_rows(cells, tables)
        if sizes and ctx.get('size_mm') is None:
            rows = [label for table in sizes.values() for label, _ in table]
            ask(f'size:{p}', p, f'{p} 적용 규격(mm)', list(dict.fromkeys(rows)), {'any': ['규격', '관경', '구경']}, [])
        for e in _notes(ctx, p):
            if re.search(r'두께\s*\d+\s*(?:mm|㎜)', e['text']) and '두께' not in task:
                ask(f'thickness:{p}', p, f'{p} 원문 두께 조건 충족 여부', ['원문 두께 조건 이내', '원문 두께 조건 초과'],
                    {'any': ['두께']}, [e['evidence_id']])
    if removal and '재사용' not in task:
        ids = [e['evidence_id'] for c in list(primary) + linked for e in _notes(ctx, c) if '재사용' in e['text']]
        if ids:
            ask('reuse', None, '철거(해체)하는 설비·자재의 재사용 여부', ['재사용하지 않음', '재사용 고려'], {'any': ['재사용']}, ids)
    return {'holds': holds, 'conflicts': conflicts, 'rules': rules, 'questions': questions, 'limits': limits}


def user_view(req):
    """What the user sees with or without an AI response."""
    holds = [h['message'] for h in req['holds']]
    return {'application_held': bool(holds), 'local_holds': holds,
            'local_conflicts': [f['message'] for f in req['conflicts']],
            'local_questions': [{k: q[k] for k in ('key', 'label', 'options', 'evidence_ids')} for q in req['questions']]}


def check(parsed, ctx, req):
    """Findings for mandatory items the response left out (severity hard, code 'incomplete_*')."""
    out = []
    def miss(code, message, item):
        out.append({'code': code, 'severity': 'hard', 'message': message, 'item': item})
    fit = {j['code']: j['fit'] for j in parsed['candidate_judgments']}
    applicable = lambda c: fit.get(c) != '부적합'
    primary = ctx.get('primary', [])
    held = [compact(x) for x in parsed['hold_reasons']]
    noted = held + [compact(x) for x in parsed['unknowns']]
    ranges = [h for h in req['holds'] if h['kind'] == 'range' and (h['code'] in primary or applicable(h['code']))]
    for h in ranges:
        if not any(any(w in t for w in RANGE_WORDS) and (h['code'] in t or len(ranges) == 1) for t in held):
            miss('incomplete_hold', f'범위 초과 보류 사유 누락: {h["message"]}', h['code'])
    for h in req['holds']:
        if h['kind'] == 'removal_base' and not any(('기준' in t or '신설' in t) and any(w in t for w in ('없', '불가', '미확정', '범위', '초과')) for t in noted):
            miss('incomplete_hold', f'기준 설치품 부재 누락: {h["message"]}', h['code'])
    reported = [set(r['evidence_ids']) for r in parsed['rules'] if r['kind'] == 'rule_conflict']
    for f in req['conflicts']:
        if all(applicable(c) for c in f['codes']) and not any(set(f['evidence_ids']) <= ids for ids in reported):
            miss('incomplete_conflict', f'규정 충돌 미보고: {f["message"]}', '/'.join(f['codes']))
    for r in req['rules']:
        if (r.get('always') or applicable(r['code'])) and not any(
                x['kind'] == r['kind'] and r['evidence_id'] in x['evidence_ids'] for x in parsed['rules']):
            miss('incomplete_rule', f'{r["evidence_id"]} 규정({r["kind"]}) 분류 누락', r['evidence_id'])
    conds = {c['key']: c for c in parsed['conditions']}
    for need in req.get('limits', []):
        stated = []
        for c in parsed['conditions']:
            if need['evidence_id'] in c['evidence_ids']:
                asked = [q['question'] for q in parsed['questions'] if q['condition_key'] == c['key']]
                stated += [limit_key(x) for x in note_limits(asked[0] if asked else c['label'])[0]]
        if limit_key(need['limit']) not in stated:
            miss('incomplete_condition', f"적용 범위 조건 누락: {need['evidence_id']}의 '{need['limit']['required']}'", need['evidence_id'])
    blobs = []
    for q in parsed['questions']:
        c = conds.get(q['condition_key']) or {}
        blobs.append((q, compact(' '.join([q['question'], c.get('label', ''), *q['options'], *c.get('options', [])]))))
    for q in req['questions']:
        if q['code'] and not applicable(q['code']):
            continue
        need = q['needles']
        candidates = [b for question, b in blobs if not ctx.get('compact_projection') or not q['code'] or any(
            (e := ctx['evidence'].get(eid)) and e['code'] == q['code'] and
            (':t' not in q['key'] or eid.startswith(q['code'] + q['key'][q['key'].rindex(':t'):] + ':'))
            for eid in question['evidence_ids'])]
        if 'variant' in need:
            ok = any(sum(_mentions(b, x) for x in need['variant']) >= 2 for b in candidates)
        else:
            ok = any(w in b for b in candidates for w in need['any'])
        if not ok:
            miss('incomplete_question', f'필수 질문 누락: {q["label"]}', q['key'])
    return out


def status_of(findings):
    """'completeness_failed' when every hard finding is a missing mandatory item."""
    hard = [f['code'] for f in findings if f['severity'] == 'hard']
    if not hard:
        return 'review_required'
    return 'completeness_failed' if all(c.startswith('incomplete_') for c in hard) else 'evidence_failed'
