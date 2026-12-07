"""Deterministic local rule typing (D50), size range checks and cross-standard risk detection.

The AI may propose rule kinds; these local readings of the source notes are the reference the
validator compares against. Numbers here come only from the registered source text.
"""
from __future__ import annotations
import re
from decimal import Decimal, localcontext
from .evidence import compact

KINDS = ('per_unit', 'daily_crew', 'multiply_daily_output', 'labor_surcharge', 'labor_cost_percentage',
         'separate_cost', 'related_standard', 'removal_ratio', 'applicability', 'rule_conflict', 'included_work')
FIXED_KINDS = ('separate_cost', 'labor_cost_percentage', 'included_work')  # decided by the source, never a user choice
CODE = r'\d{1,2}-\d{1,2}-\d{1,2}'
PCT = r'(\d+(?:\.\d+)?)\s*%'

# ---------------------------------------------------------------- numeric limits in notes (TASK-006D)

UNIT = r'(mm|cm|km|m2|m3|m|kg|kW|kPa|MPa|t|톤|단|층|개|대|회|본|매|%|℃|°|V|A|L|인치|시간|개월|년|일)'
NUM = r'(?<![\d.])(\d+(?:\.\d+)?)'
WORDS = {'이하': '<=', '미만': '<', '이상': '>=', '초과': '>'}
SAY = {'<=': '이하', '<': '미만', '>=': '이상', '>': '초과'}


def _plain(x):
    return format(Decimal(x).normalize(), 'f')


def _flat(text):
    import unicodedata
    t = unicodedata.normalize('NFKC', text or '').replace('∼', '~').replace('～', '~')
    return re.sub('[øØφΦ]', ' ', t)


def limit_text(text):
    """The comparable form of a range fragment ('ø32mm이하' -> '32mm이하')."""
    return compact(_flat(text))


def note_limits(text):
    """Numeric applicability limits written in a source text, e.g. 'ø32mm이하' or '0.3∼0.5m'.
    Returns (limits, unreadable): each limit has unit, bounds [(op, value)], the source fragment and the word
    before it; unreadable lists number + direction-word fragments whose unit is not understood."""
    t = _flat(text)
    found, taken = [], []

    def add(m, unit, bounds):
        before = re.findall(r'[가-힣A-Za-z]+', t[:m.start()])
        found.append({'unit': unit, 'bounds': [(op, _plain(v)) for op, v in bounds], 'text': compact(m.group(0)),
                      'subject': before[-1] if before else '', 'required': _say(unit, bounds)})
        taken.append(m.span())
    for m in re.finditer(NUM + r'\s*' + UNIT + r'?\s*~\s*' + NUM + r'\s*' + UNIT + r'(?![A-Za-z])', t):
        if m.group(2) in (None, m.group(4)):
            add(m, m.group(4), [('>=', m.group(1)), ('<=', m.group(3))])
    free = lambda m: not any(a < m.end() and m.start() < b for a, b in taken)
    for m in re.finditer(NUM + r'\s*' + UNIT + r'\s*(이하|미만|이상|초과)', t):
        if free(m):
            add(m, m.group(2), [(WORDS[m.group(3)], m.group(1))])
    unreadable = [compact(m.group(0)) for m in re.finditer(NUM + r'\s*(\S{0,4}?)\s*(이하|미만|이상|초과)', t) if free(m)]
    return found, unreadable


def _say(unit, bounds):
    if len(bounds) == 2:
        return f'{_plain(bounds[0][1])}∼{_plain(bounds[1][1])}{unit}'
    op, v = bounds[0]
    return f'{_plain(v)}{unit} {SAY[op]}'


def limit_key(limit):
    return limit['unit'], tuple((op, _plain(v)) for op, v in limit['bounds'])


def within(limit, value):
    """True when the entered value meets every bound of the limit."""
    x = Decimal(str(value))
    test = {'<=': x.__le__, '<': x.__lt__, '>=': x.__ge__, '>': x.__gt__}
    return all(test[op](Decimal(v)) for op, v in limit['bounds'])


def conditional_base_note(text, notes):
    """Find an explicitly complementary base scope for a single conditional add-on."""
    addon = re.fullmatch(
        r'(?:비고[-–·:]?)?(?P<object>[가-힣a-z][가-힣a-z0-9·]{0,46}[을를])'
        r'(?P<action>필요로할|사용하는|설치하는|적용하는)경우(?:에는|는)?'
        r'(?:본품의)?\d+(?:\.\d+)?%를?(?:가산|할증)한다[.]?', compact(text))
    if not addon:
        return None
    negative = {'필요로할': '필요로하지않는', '사용하는': '사용하지않는',
                '설치하는': '설치하지않는', '적용하는': '적용하지않는'}
    scope = '본품은' + addon['object'] + negative[addon['action']] + '기준이다'
    matches = [e for e in notes if re.sub(r'^(?:\[주\])?\d{0,2}(?=본품은)', '',
                                        compact(e['text'])).rstrip('.') == scope]
    return matches[0] if len(matches) == 1 else None


def optional_analogy_target(text):
    """Only an optional, separately named use of the current standard."""
    target = re.fullmatch(r'(?:\[주\])?\d{0,2}([가-힣a-z][가-힣a-z0-9·]{0,46})의경우'
                          r'본품을준용하여적용할수있다[.]?', compact(text))
    return target[1] if target else None


def classify_note(text):
    """Return {'kind', ...} for a source note. 'confident' marks readings the validator enforces."""
    t = ' '.join((text or '').split())
    m = re.search(r'시공량[^.]*?' + PCT + r'[^.]*?(증|감)', t)
    if m:
        p = Decimal(m.group(1))
        with localcontext() as ctx:
            ctx.prec = 28
            mult = Decimal(1) + p / 100 if m.group(2) == '증' else Decimal(1) - p / 100
        return {'kind': 'multiply_daily_output', 'percent': m.group(1), 'direction': m.group(2),
                'multiplier': format(mult.normalize(), 'f'), 'confident': True}
    m = re.search(r'공구손료[^.]*?인력품의\s*' + PCT, t)
    if m:
        return {'kind': 'labor_cost_percentage', 'percent': m.group(1), 'subject': 'tool_cost', 'confident': True}
    m = re.search(r'철거는\s*신설의\s*' + PCT, t)
    if m:
        listed = re.findall(CODE, t.split('[목록]', 1)[1]) if '[목록]' in t else []
        return {'kind': 'removal_ratio', 'percent': m.group(1), 'applies_to': listed,
                'reuse': '재사용을 고려치 않을' not in t, 'confident': True}
    m = re.search(r'(' + CODE + r')[^~’]*~\s*(' + CODE + r')[^’]*’?\s*의?\s*각\s*항목을\s*우선\s*적용', t)
    if m:
        return {'kind': 'related_standard', 'relation': 'specific_priority', 'range': [m.group(1), m.group(2)],
                'confident': True}
    m = re.findall(r'[‘\']\s*(' + CODE + r')[^’\']*[’\']\s*를\s*적용', t)
    if m:
        return {'kind': 'related_standard', 'relation': 'apply_other', 'codes': m, 'confident': True}
    if re.search(r'별도\s*(계상|반영|계산)', t):
        return {'kind': 'separate_cost', 'subject': 'tool_cost' if '공구손료' in t else None, 'confident': True}
    if re.search(r'할증|가산', t):
        return {'kind': 'labor_surcharge', 'confident': False}
    if re.search(r'포함', t):
        # a plain "this item includes ..." statement (no limit, no basis wording) is a fixed rule
        sure = bool(re.search(r'포함(한다|된다|하고\s*있다|되어\s*있다)', t)) and not note_limits(t)[0] and '기준' not in t
        return {'kind': 'included_work' if sure else 'applicability', 'relation': 'included_work', 'confident': sure}
    return {'kind': 'applicability', 'confident': False}


def code_key(code):
    return tuple(int(x) for x in code.split('-'))


def in_code_range(code, lo, hi):
    return len(code.split('-')) == 3 and code_key(lo) <= code_key(code) <= code_key(hi)


# ---------------------------------------------------------------- sizes

SIZE_PATTERNS = [r'(\d+(?:\.\d+)?)\s*[aA](?![a-zA-Z])', r'[øØΦφ]\s*(\d+(?:\.\d+)?)', r'(\d+(?:\.\d+)?)\s*(?:mm|㎜)']


def parse_size(text):
    """Nominal size in mm from task text. 'A' and 'ø' notations win over plain mm (often a thickness).
    None if absent or ambiguous."""
    for pats in (SIZE_PATTERNS[:2], SIZE_PATTERNS[2:]):
        found = {Decimal(x) for pat in pats for x in re.findall(pat, text or '')}
        if found:
            return found.pop() if len(found) == 1 else None
    return None


def label_range(label):
    """'ø20∼25' -> (20,25); 'ø25 이하' -> (None,25); '300' -> (300,300); else None."""
    s = compact(label).replace('ø', '').replace('φ', '').replace('~', '∼')
    m = re.fullmatch(r'(\d+(?:\.\d+)?)∼(\d+(?:\.\d+)?)', s)
    if m:
        return Decimal(m.group(1)), Decimal(m.group(2))
    m = re.fullmatch(r'(\d+(?:\.\d+)?)이하', s)
    if m:
        return None, Decimal(m.group(1))
    m = re.fullmatch(r'(\d+(?:\.\d+)?)', s)
    if m:
        return Decimal(m.group(1)), Decimal(m.group(1))
    return None


def is_size_header(path):
    return bool(re.search(r'규격|구경|size', compact(' '.join(path or [])), re.I))


def size_rows(evidence, tables):
    """{(code, table_no): [(row_label, (lo,hi))]} for tables whose label column is a size."""
    out = {}
    for t in tables:
        hdr = (t.get('header_paths') or {}).get('c1')
        if t.get('status') != 'complete' or not is_size_header(hdr):
            continue
        rows = {}
        for e in evidence:
            if e['kind'] == 'cell' and e['table_no'] == t['table_no'] and e['row_path']:
                rng = label_range(e['row_path'][-1])
                if rng:  # halves of a side-by-side table share row ids, so the label is part of the key
                    rows[(e['row_id'], e['row_path'][-1])] = (e['row_path'][-1], rng)
        if rows:
            out[t['table_no']] = list(rows.values())
    return out


def covers(rng, size):
    lo, hi = rng
    return (lo is None or size >= lo) and size <= hi


def range_check(code, evidence, tables, size, *, include_columns=False):
    """Local range finding for one standard: within / out_of_range / no_size_table."""
    if size is None:
        return {'code': code, 'status': 'size_unknown'}
    tabs = size_rows(evidence, tables)
    if include_columns:
        for t in tables:
            if t['status'] != 'complete' or t['table_no'] in tabs:
                continue
            paths = [t['header_paths'][c] for c, role in (t.get('roles') or {}).items() if role == 'value']
            if not paths or any(not path for path in paths):
                continue
            labels = list(dict.fromkeys(path[-1] for path in paths))
            explicit = all(re.search(r'ø|φ|mm', compact(label)) for label in labels)
            if explicit or all(is_size_header(path[:-1]) for path in paths):
                rows = [(label, label_range(compact(label).replace('mm', ''))) for label in labels]
                if rows and all(rng is not None for _, rng in rows):
                    tabs[t['table_no']] = rows
    if not tabs:
        return {'code': code, 'status': 'no_size_table'}
    hits = [t for t, rows in tabs.items() if any(covers(r, size) for _, r in rows)]
    maxima = [max(r[1] for _, r in rows) for rows in tabs.values()]
    if hits:
        return {'code': code, 'status': 'within', 'tables': hits}
    return {'code': code, 'status': 'out_of_range', 'size_mm': format(size, 'f'),
            'max_listed_mm': format(max(maxima), 'f'), 'tables': list(tabs)}


# ---------------------------------------------------------------- cross-standard risks

# Work items that a standard may already include and another standard may price separately.
# ('보온' is deliberately absent: every insulation standard mentions it, so it signals nothing.)
WORK_TERMS = {'플랜지': ('플랜지', 'flange'), '용접': ('용접', 'weld'), '수압시험': ('수압시험',),
              '절단': ('절단', 'cutting'), '앵커': ('앵커', 'anchor')}


def cross_findings(sections, primary=None):
    """sections: {code: {'title', 'notes': [(evidence_id, text)], 'range': {...}}} -> list of findings.

    Findings are shown to the reviewer whether or not the AI reported them. With `primary`, only risks
    that involve a primary candidate are kept (comparison-only pairs are noise for the reviewer).
    """
    out = []
    typed = {c: [(eid, txt, classify_note(txt)) for eid, txt in s['notes']] for c, s in sections.items()}
    tool_pct = [(c, eid) for c, ns in typed.items() for eid, _, k in ns if k['kind'] == 'labor_cost_percentage']
    tool_sep = [(c, eid) for c, ns in typed.items() for eid, _, k in ns
                if k['kind'] == 'separate_cost' and k.get('subject') == 'tool_cost']
    pairs = {}
    for a, ea in tool_pct:
        for b, eb in tool_sep:
            if a != b:
                ids = pairs.setdefault((a, b), [])
                ids += [x for x in (ea, eb) if x not in ids]
    for (a, b), ids in pairs.items():
        out.append({'code': 'tool_cost_double_count_risk', 'severity': 'review', 'codes': [a, b], 'evidence_ids': ids,
                    'message': f'{a}는 공구손료를 인력품의 비율로 계상하고 {b}는 별도 계상한다. 함께 산정하면 이중 계상 위험'})
    for a, ns in typed.items():
        inc = ' '.join(txt for _, txt, k in ns if k.get('relation') == 'included_work' or '포함' in txt)
        for term, syn in WORK_TERMS.items():
            if term not in inc:
                continue
            for b, s in sections.items():
                if b == a:
                    continue
                blob = compact(s['title'] + ' ' + ' '.join(t for _, t in s['notes']))
                if any(compact(x) in blob for x in syn):
                    ids = [eid for eid, txt, _ in ns if term in txt][:1]
                    out.append({'code': 'included_work_overlap', 'severity': 'review', 'codes': [a, b],
                                'evidence_ids': ids, 'term': term,
                                'message': f'{a}에 {term} 작업이 포함되어 있다. {b}를 추가 적용하면 중복 계상 위험'})
    for b, ns in typed.items():
        for eid, _, k in ns:
            if k['kind'] == 'removal_ratio':
                for a in k['applies_to']:
                    if a in sections:
                        rng = sections[a].get('range') or {}
                        out.append({'code': 'removal_ratio_link', 'severity': 'info', 'codes': [b, a], 'evidence_ids': [eid],
                                    'message': f'{a} 철거는 {b}에 따라 신설의 {k["percent"]}%(재사용 미고려)'})
                        if rng.get('status') == 'out_of_range':
                            out.append({'code': 'removal_ratio_base_missing', 'severity': 'review', 'codes': [b, a],
                                        'evidence_ids': [eid],
                                        'message': f'{a} 신설품이 규격 범위 밖이라 {b} 철거 비율도 적용할 기준이 없음'})
            if k.get('relation') == 'specific_priority':
                lo, hi = k['range']
                specific = [c for c in sections if c != b and in_code_range(c, lo, hi)]
                if specific:
                    out.append({'code': 'specific_standard_priority', 'severity': 'info', 'codes': [b] + specific,
                                'evidence_ids': [eid], 'range': [lo, hi],
                                'message': f'{lo}~{hi}의 개별 해체 품셈({", ".join(specific)})이 {b}보다 우선'})
    for c, s in sections.items():
        rng = s.get('range') or {}
        if rng.get('status') == 'out_of_range':
            out.append({'code': 'size_out_of_range', 'severity': 'review', 'codes': [c], 'evidence_ids': [],
                        'message': f'{c} 표의 최대 규격 {rng["max_listed_mm"]}mm < 요청 {rng["size_mm"]}mm: 보간·외삽 금지'})
    if primary:
        out = [f for f in out if set(f['codes']) & set(primary)]
    return out
