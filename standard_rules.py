"""TASK-004: reviewed, data-driven calculation rules (no per-standard Python).

A rule spec is a person-written JSON file that picks a source table, role labels, column choices and a
disposition for every note of the standard. It contains no coefficient: every number is read from the
registered PDF's cells and notes. build() resolves a spec into a frozen payload and refuses anything the
common processors cannot represent; approve() stores it only after a named person confirms every cited
evidence ID and the payload hash; evaluate_rule() runs the stored payload (per_unit, daily_crew,
removal_ratio, adjustments, direct-expense rules) without any AI. Only approve() writes standard_rules,
so AI drafts are never promoted automatically.
"""
from __future__ import annotations
import argparse, hashlib, itertools, json, re, sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal as D, localcontext
from pathlib import Path
import fitz
import general_conditions
from db_engine import PDF_HASH, ENGINE, connect as base_connect, seed, dumps, stamp, decimal, exact, norm
from standard_search import compound_coating
from ai_assist.evidence import build_section, compact, EXTRACTOR_VERSION
from ai_assist.rules import (classify_note, conditional_base_note, optional_analogy_target, label_range, covers,
                            note_limits, limit_text, within, in_code_range)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS standard_rules (
    rule_id TEXT PRIMARY KEY, document_hash TEXT NOT NULL REFERENCES documents(sha256),
    rule_key TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
    status TEXT NOT NULL CHECK(status='reviewed_verified'),
    payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
    reviewer TEXT NOT NULL CHECK(length(trim(reviewer))>0), reviewed_at TEXT NOT NULL,
    checked_json TEXT NOT NULL, ai_draft_id INTEGER REFERENCES ai_drafts(draft_id), note TEXT,
    UNIQUE(document_hash, rule_key, revision));
CREATE TRIGGER IF NOT EXISTS standard_rules_no_update BEFORE UPDATE ON standard_rules
BEGIN SELECT RAISE(ABORT,'registered rules are immutable; register a new revision'); END;
CREATE TRIGGER IF NOT EXISTS standard_rules_no_delete BEFORE DELETE ON standard_rules
BEGIN SELECT RAISE(ABORT,'registered rules are immutable'); END;
'''
SPEC_VERSION = 'rule-spec-v1'
TYPES = ('per_unit', 'daily_crew', 'removal_ratio')
SPEC_KEYS = {'spec', 'division', 'code', 'page', 'calculation_type', 'phase', 'phase_labels', 'table', 'quantity', 'roles',
             'selectors', 'conditions', 'adjustments', 'notes', 'info_reasons', 'unused_tables', 'base_rule', 'ratio_note', 'ratio_category', 'specific_removal',
             'row_scope', 'manual_pipe_crew', 'plant_valve_tables', 'plant_pipe_scope', 'plant_pump_tables', 'dash_not_counted', 'misc_steel', 'insulation_machine_room', 'valve_insulation', 'plant_insulation'}
DISPOSITIONS = ('applicability', 'includes', 'separate_review', 'separate_cost_decision', 'labor_percentage', 'combined_cost_hold',
                'output_multiplier', 'labor_surcharge', 'removal_ratio', 'relocation', 'specific_priority', 'info',
                'base_only', 'optional_analogy')
ROLE_UNITS = {'labor': ('인', '인·일'), 'equipment': ('대', '대·일')}
PHASE_NAMES = {'install': '설치', 'remove': '해체(철거)', 'install_remove': '설치·해체 1회'}
RESERVED = {'rule_key', 'target_confirm', 'special', 'phase', 'rule_qty', 'install_qty', 'remove_qty', 'equipment_spec'}
SPECIAL = general_conditions.SPECIAL


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(payload):
    return hashlib.sha256(dumps(payload).encode('utf-8')).hexdigest()


def plain(value):
    return format(value.normalize(), 'f')


# ---------------------------------------------------------------- storage

def migrate(path, marker='standard_rules', schema=SCHEMA):
    """Add new tables (default: the rule table). An existing database without `marker` is first copied
    with the SQLite backup API. Existing tables and rows are never altered."""
    path, backup = Path(path), None
    if path.exists() and path.stat().st_size:
        with closing(sqlite3.connect(path)) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables and marker not in tables:
                backup = path.with_name(f'{path.name}.bak-{datetime.now():%Y%m%d%H%M%S%f}')
                require(not backup.exists(), '백업 파일이 이미 있습니다.')
                with closing(sqlite3.connect(backup)) as dst:
                    con.backup(dst)
    with closing(base_connect(path)) as con:
        con.executescript(schema)
    return backup


def has_table(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='standard_rules'").fetchone() is not None


def lookup(con, digest, rule_key):
    """Latest revision for exactly this document version, integrity-checked. None if absent."""
    if not has_table(con) or not isinstance(rule_key, str):
        return None
    row = con.execute('SELECT * FROM standard_rules WHERE document_hash=? AND rule_key=? ORDER BY revision DESC LIMIT 1',
                      (digest, rule_key)).fetchone()
    if row is None:
        return None
    row = dict(row)
    payload = json.loads(row['payload_json'])
    require(sha(payload) == row['payload_sha256'] and payload['document_hash'] == digest and payload['rule_key'] == rule_key,
            '등록 규칙의 무결성 확인에 실패했습니다.')
    return row, payload


def list_rules(con, digest):
    if not has_table(con):
        return []
    return [dict(r) for r in con.execute(
        'SELECT rule_id,rule_key,revision,reviewer,reviewed_at,payload_sha256 FROM standard_rules WHERE document_hash=? ORDER BY rule_key,revision', (digest,))]


# ---------------------------------------------------------------- building a rule from source evidence

def parse_basis(basis):
    m = re.fullmatch(r'(\d+(?:\.\d+)?)?([^\d당][^당]*)당', (basis or '').replace(' ', ''))
    require(m, f'표의 기준 단위를 해석할 수 없습니다: {basis}')
    return m.group(2), m.group(1) or '1'


def upto(label):
    """'15 ㎾ 이하' -> (Decimal('15'), '㎾'); rows of successive upper limits (TASK-004B). None otherwise."""
    m = re.fullmatch(r'(\d+(?:\.\d+)?)(\D*)이하', compact(label))
    return (D(m.group(1)), m.group(2)) if m else None


def band_of(label):
    s = compact(label).replace('~', '∼')
    m = re.fullmatch(r'(\d+(?:\.\d+)?)m이하', s)
    if m:
        return ['0', m.group(1)]
    m = re.fullmatch(r'(\d+(?:\.\d+)?)m초과∼(\d+(?:\.\d+)?)m이하', s)
    require(m, f'높이 구간 머리글을 해석할 수 없습니다: {label}')
    return [m.group(1), m.group(2)]


def surcharge_percent(text):
    found = re.findall(r'(\d+(?:\.\d+)?)\s*%[^.%]{0,12}?(?:가산|할증)', ' '.join(text.split()))
    require(len(found) == 1, '지원하지 않는 할증 규정(비율을 하나로 특정할 수 없음): 등록 보류')
    return found[0]


COATING_PAGES = {'11-1-3': 692, '11-2-2': 693, '11-2-4': 694, '11-2-5': 694, '11-2-6': 694}


def combined_coating_note(spec,text):
    return spec.get('division')=='건축' and spec.get('code') in COATING_PAGES and '공구손료및잡재료비' in compact(text)


def check_dispositions(spec, notes, calc, pipe_profile=None):
    """Every note of the section needs a disposition that does not simplify away what the text says."""
    given = spec.get('notes', {})
    require(set(given) == {str(n) for n in notes}, f'모든 주석에 처리 방법을 지정해야 합니다: {sorted(notes)}')
    reasons = spec.get('info_reasons', {})
    for n, e in notes.items():
        disp, text = given[str(n)], e['text']
        require(disp in DISPOSITIONS, f'지원하지 않는 주석 처리: {disp}')
        joined = compact(text)
        if (spec.get('division'),spec.get('code'),spec.get('page'),n)==('공통','2-8-8',109,3):
            require(disp=='separate_review' and '재료량은할증이포함' in joined and '손율' in joined,
                    '보호망 참고 재료량의 할증·손율은 인력 공량과 별도로 검토해야 합니다.')
            continue
        if combined_coating_note(spec,text):
            require(disp == 'combined_cost_hold', f'{e["evidence_id"]} 합산율은 근거 없이 비목별로 배분할 수 없습니다.')
            continue
        require(disp != 'combined_cost_hold', f'{e["evidence_id"]} 지원하는 도장 합산율 근거가 아닙니다.')
        if (spec.get('division') == '건축' and spec.get('code') in COATING_PAGES
                and '비계사용시높이별품할증' in joined and '11-1-1' in text):
            require(disp == 'separate_review', f'{e["evidence_id"]} 비계 높이 할증은 별도 검토가 필요합니다.')
            continue
        if pipe_profile and n in pipe_profile[1]:
            require(disp == 'info' and str(reasons.get(str(n), '')).strip(), '인력시공 범위에서 제외한 보정 근거를 표시하세요.')
            continue
        if pipe_profile and n == pipe_profile[3]:
            require(disp == 'labor_percentage', '인력시공의 공구손료 근거를 지정하세요.')
            continue
        if spec.get('valve_insulation') is True and n in (2,5):
            require(disp=='info' and str(reasons.get(str(n),'')).strip(),'밸브 보온 비고 및 [주]③ 처리 근거가 필요합니다.')
            continue
        k = classify_note(text)
        allowed = None
        if k['confident']:
            allowed = {'labor_cost_percentage': ('labor_percentage',), 'multiply_daily_output': ('output_multiplier',),
                       'separate_cost': ('separate_review', 'separate_cost_decision'), 'removal_ratio': ('removal_ratio',),
                       'included_work': ('includes',)}.get(k['kind'])
            if k.get('relation') == 'specific_priority':
                allowed = ('specific_priority',)
            if k.get('relation') == 'apply_other':
                allowed = ('separate_review',)
            if k['kind'] == 'separate_cost' and k.get('subject') == 'tool_cost' and calc == 'removal_ratio':
                allowed = ('separate_cost_decision',)  # tool cost must be decided, never silently dropped or doubled
        if allowed:
            require(disp in allowed, f'{e["evidence_id"]}는 {"/".join(allowed)} 처리만 가능합니다(지정: {disp}).')
        elif re.search(r'할증|가산', text):
            if conditional_base_note(text, notes.values()):
                require(calc == 'per_unit' and disp == 'base_only',
                        f'{e["evidence_id"]} 가산의 산정 기초가 미확정입니다. 가산 없는 기본품 범위로 검토하세요.')
            else:
                require(disp == 'labor_surcharge', f'{e["evidence_id"]} 할증 규정은 원문 근거에 따라 처리해야 합니다.')
        elif '%' in text:
            require(disp in ('labor_surcharge', 'info'), f'{e["evidence_id"]} 비율 규정을 처리할 수 없습니다. 등록 보류.')
        if disp == 'info':
            require(isinstance(reasons.get(str(n)), str) and reasons[str(n)].strip(), f'{e["evidence_id"]} info 처리 사유가 필요합니다.')
        if disp == 'base_only':
            require(calc == 'per_unit' and not k['confident'] and conditional_base_note(text, notes.values()),
                    f'{e["evidence_id"]} 가산 조건과 가산 없는 기본품 범위를 원문에서 모두 확인해야 합니다.')
        if disp == 'optional_analogy':
            require(calc == 'per_unit' and optional_analogy_target(text),
                    f'{e["evidence_id"]} 다른 작업에 준용할 수 있다는 원문이 필요합니다.')
        if disp == 'relocation':
            require(calc == 'removal_ratio' and re.search(r'이설|재\s*설치', text), f'{e["evidence_id"]}는 이설 규정이 아닙니다.')
        expected = {'labor_percentage': 'labor_cost_percentage', 'output_multiplier': 'multiply_daily_output',
                    'removal_ratio': 'removal_ratio'}.get(disp)
        if expected:
            require(k['kind'] == expected, f'{e["evidence_id"]} 원문에서 {expected} 규정을 읽지 못했습니다.')
        if disp == 'separate_cost_decision':
            require(k['kind'] == 'separate_cost', f'{e["evidence_id"]}는 별도계상 규정이 아닙니다.')
        if disp == 'specific_priority':
            require(k.get('relation') == 'specific_priority', f'{e["evidence_id"]}는 개별 품셈 우선 규정이 아닙니다.')
    return {n: given[str(n)] for n in notes}


def table_lines(spec, table_cells, calc, phases):
    """Resolve source cells into lines {select, phase, resources[, daily_output, output_cell]}."""
    require(all(c.get('calculation_status', 'ready') == 'ready' for c in table_cells),
            '표 값의 단위 또는 병합 열 적용 범위가 미확정입니다. 원문 근거를 확인하세요.')
    roles = spec.get('roles') or []
    require(roles and all(r.get('kind') in ROLE_UNITS and r.get('match') for r in roles), '직종·장비 지정이 필요합니다.')
    selectors = spec.get('selectors') or []
    require(len({s.get('key') for s in selectors}) == len(selectors), '선택 항목 키 중복')

    def role_of(cell):
        blob = compact(' '.join((cell['row_path'] or []) + (cell['col_path'] or [])))
        hit = [r for r in roles if compact(r['match']) in blob]
        require(len(hit) == 1, f'{cell["evidence_id"]}의 직종·장비를 하나로 정할 수 없습니다.')
        return hit[0]

    def members(cell, s):
        if s['kind'] == 'size':
            label = cell['row_path'][0 if spec.get('valve_insulation') is True else -1] if cell['row_path'] else ''
            require(label_range(label), f'{cell["evidence_id"]} 행은 규격이 아닙니다: {label}')
            return [label]
        if s['kind'] == 'band':
            band_of(cell['col_path'][-1])
            return [cell['col_path'][-1]]
        if s['kind'] == 'upto':
            label = cell['row_path'][-1] if cell['row_path'] else ''
            require(upto(label), f'{cell["evidence_id"]} 행은 "N 이하" 구간이 아닙니다: {label}')
            return [label]
        require(s['kind'] == 'choice' and s.get('values'), f'지원하지 않는 선택 방식: {s.get("kind")}')
        labels = {compact(x) for x in (cell['col_path'] or []) + (cell['row_path'] or [])}
        blob = compact(' '.join((cell['col_path'] or []) + (cell['row_path'] or [])))
        # An exact header match wins ('75 ㎾ 이하' must not also claim the '0.75 ㎾ 이하' row);
        # otherwise a shared column belongs to every listed value it names.
        hit = [v for v in s['values'] if compact(v) in labels] or [v for v in s['values'] if compact(v) in blob]
        require(hit, f'{cell["evidence_id"]}에 해당하는 {s["key"]} 값이 없습니다.')
        return hit

    def resource(cell, role):
        unit, out_unit = ROLE_UNITS[role['kind']]
        require(cell['unit'] == unit, f'{cell["evidence_id"]} 단위 {cell["unit"]} ≠ {unit}')
        require(D(cell['value']) > 0, f'{cell["evidence_id"]} 값이 양수가 아닙니다.')
        return {'name': role['match'], 'kind': role['kind'], 'unit': out_unit, 'factor': cell['value'], 'cell': cell['evidence_id']}

    values = {s['key']: [] for s in selectors}
    def note_values(cell, s):
        got = members(cell, s)
        values[s['key']] += [v for v in got if v not in values[s['key']]]
        return got

    lines, unavailable, used = [], [], set()
    if calc == 'per_unit':
        found = {}
        for cell in table_cells:
            role = role_of(cell)
            for combo in itertools.product(*[note_values(cell, s) for s in selectors]):
                slot = found.setdefault(combo, {})
                require(role['match'] not in slot, f'{cell["evidence_id"]}: 같은 조합에 {role["match"]} 값이 둘입니다.')
                slot[role['match']] = resource(cell, role)
        for combo in itertools.product(*[values[s['key']] for s in selectors]):
            slot = found.get(combo)
            if not slot:
                unavailable.append(dict(zip(values, combo)))
                continue
            require(len(slot) == len(roles), f'표 조합 {combo}에 일부 직종 값이 없습니다.')
            lines.append({'select': dict(zip(values, combo)), 'phase': phases[0],
                          'resources': [slot[r['match']] for r in roles]})
            used |= {x['cell'] for x in slot.values()}
    else:
        unit = (spec.get('quantity') or {}).get('unit')
        require(unit and len(selectors) == 1 and selectors[0]['kind'] == 'band', '일일 작업조 규칙은 시공량 단위와 구간 선택 1개가 필요합니다.')
        s = selectors[0]
        outputs = [c for c in table_cells if c['unit'] == unit]
        crew = [c for c in table_cells if c['unit'] != unit]
        for c in outputs:
            note_values(c, s)
        labels = spec['phase_labels']
        for phase, label in labels.items():
            for band in values[s['key']]:
                out = [c for c in outputs if (not c['row_path'] if label is None else label in c['row_path']) and c['col_path'][-1] == band]
                require(len(out) == 1, f'{label} {band} 일일 시공량 칸이 하나가 아닙니다.')
                members_ = [c for c in crew if label is None or label in c['row_path']]
                slot = {}
                for c in members_:
                    role = role_of(c)
                    require(role['match'] not in slot, f'{label} 작업조에 {role["match"]}가 둘입니다.')
                    slot[role['match']] = resource(c, role)
                require(len(slot) == len(roles), f'{label} 작업조 구성이 지정과 다릅니다.')
                lines.append({'select': {s['key']: band}, 'phase': phase, 'daily_output': out[0]['value'],
                              'output_cell': out[0]['evidence_id'], 'resources': [slot[r['match']] for r in roles]})
                used |= {out[0]['evidence_id']} | {x['cell'] for x in slot.values()}
    require(used == {c['evidence_id'] for c in table_cells}, '사용하지 않은 표 값이 있습니다. 규칙이 표를 온전히 표현해야 합니다.')
    out_selectors = []
    for s in selectors:
        item = {'key': s['key'], 'label': s['label'], 'kind': s['kind'], 'values': values[s['key']]}
        require(re.fullmatch(r'[a-z][a-z0-9_]{0,30}', s['key']) and s['key'] not in RESERVED, f'선택 키 오류: {s["key"]}')
        if s['kind'] == 'choice':
            require(set(values[s['key']]) == set(s['values']), f'{s["key"]} 선택값이 표에 없습니다.')
        if s['kind'] == 'band':
            item['bounds'] = {v: band_of(v) for v in values[s['key']]}
        if s['kind'] == 'upto':  # each row covers (previous upper limit, its own upper limit]
            rows = sorted((upto(v), v) for v in values[s['key']])
            require(len({u for (_, u), _ in rows}) == 1 and len({n for (n, _), _ in rows}) == len(rows), f'{s["key"]} 구간의 단위가 다르거나 상한이 중복됩니다.')
            item['values'] = [v for _, v in rows]
            item['bounds'] = {v: [plain(rows[i - 1][0][0]) if i else '0', plain(n)] for i, ((n, _), v) in enumerate(rows)}
        out_selectors.append(item)
    return lines, unavailable, out_selectors


def build(doc, index, digest, spec, con=None):
    """Resolve a spec against the registered document. Raises ValueError for anything not representable."""
    require(isinstance(spec, dict) and spec.get('spec') == SPEC_VERSION, 'rule-spec-v1 형식이 아닙니다.')
    require(not set(spec) - SPEC_KEYS, f'알 수 없는 항목: {sorted(set(spec) - SPEC_KEYS)}')
    calc = spec.get('calculation_type')
    require(calc in TYPES, f'지원하지 않는 계산 유형: {calc}')
    code, page, division = spec['code'], spec['page'], spec['division']
    coating = division == '건축' and code in COATING_PAGES
    if coating:
        surface = '수성페인트 롤러칠' if code == '11-2-2' else '철재면'
        require(digest == PDF_HASH and page == COATING_PAGES[code] and calc == 'per_unit'
                and spec.get('phase') == 'install' and spec.get('table') == 1,
                f'도장 공량 규칙은 확인한 2026 원문의 {surface} 단위당 작업만 지원합니다.')
    machine_room = spec.get('insulation_machine_room') is True
    valve_insulation = spec.get('valve_insulation') is True
    if 'valve_insulation' in spec:
        require(valve_insulation and (code,page,division,calc,spec.get('table'))==('3-2-1',722,'기계설비','per_unit',1) and digest==PDF_HASH,
                '밸브 보온 보정은 검증된 2026 PDF 722쪽 표만 지원합니다.')
    if 'insulation_machine_room' in spec:
        require(machine_room and code=='3-1-1' and page==721 and division=='기계설비' and digest==PDF_HASH and spec.get('manual_pipe_crew') is True,
                '기계실 보온 보정은 확인된 2026 직관 보온 작업조만 지원합니다.')
    sec, ev = build_section(doc, index, digest, page, code)
    if code == '1-1-2' and page == 701 and spec.get('manual_pipe_crew') is True and sec['meta'].get(702, {}).get('division') == '기계설비부문':
        # Page 701 starts the chapter without a division banner; the same section continues under the banner on 702.
        ev = [{**e, 'division': '기계설비부문'} for e in ev]
    require(ev and (ev[0]['division'] or '').startswith(division), f'원문 부문이 다릅니다: {ev[0]["division"] if ev else None}')
    if 'plant_insulation' in spec:  # TASK-011C: 13-3-1 pipe보온 tables, parts and the [주]⑨ formula
        import standard_plant_insulation
        return {**standard_plant_insulation.rule_payload(doc, con, sec, ev, spec, digest), 'definition': spec}
    if spec.get('misc_steel') is True:  # TASK-010G: 9-1-2 잡철물 with its remark adjustments and [주]⑦ rates
        import standard_misc_steel
        return {**standard_misc_steel.rule_payload(doc, con, sec, ev, spec, digest), 'definition': spec}
    if 'plant_pipe_scope' in spec:  # 13-1-1: values come only from a separately approved source mapping
        import plant_table_review
        return {**plant_table_review.rule_payload(doc, con, sec, ev, spec, digest), 'definition': spec}
    titled = {'plant_valve_tables': ('13-1-3', 790, {1, 2, 3}), 'plant_pump_tables': ('13-5-12', 841, {1, 3})}
    titled = next((v for k, v in titled.items() if spec.get(k) is True), None)  # one source table per selectable type
    require(not titled or (titled[:2] == (code, page) and division == '기계설비' and calc == 'per_unit'
                           and 'table' not in spec and not set(spec) & {'row_scope', 'manual_pipe_crew'}),
            '여러 표 규칙(13-1-3 밸브·13-5-12 펌프)은 지정 원문 쪽의 단위당 품으로만 등록합니다.')
    notes = {int(e['evidence_id'].split(':n')[1]): e for e in ev if e['kind'] == 'note'}
    cells = [e for e in ev if e['kind'] == 'cell']
    unit_reviews = {}
    if con is not None and any(e.get('unit_source')=='unit_not_printed' and
                               any(u['kind']=='table_unit_declaration' for u in e.get('unit_candidates', [])) for e in cells):
        from evidence_review import reviewed_units
        cells = reviewed_units(con, digest, page, code, cells)
        unit_reviews = {e['evidence_id']:e for e in cells if 'unit_review_sha256' in e}
    pipe_profile = None
    if 'manual_pipe_crew' in spec:
        from standard_pipe_layout import PROFILES, read_crew, manual_rate
        pipe_profile = PROFILES.get(code)
        require(spec['manual_pipe_crew'] is True and pipe_profile and page == pipe_profile[0] and division == '기계설비'
                and calc == 'daily_crew' and spec.get('phase') == 'install' and spec.get('table') == 1
                and not set(spec) & {'roles', 'selectors', 'conditions', 'adjustments', 'row_scope', 'phase_labels', 'quantity'},
                '인력시공 배관 작업조는 지정 원문과 고정 적용 범위로만 등록할 수 있습니다.')
    disp = check_dispositions(spec, notes, calc, pipe_profile)
    unused = spec.get('unused_tables', {})
    table_no = spec.get('table')
    table_nos = titled[2] if titled else {table_no}
    for t in sec['tables']:
        if t['status'] != 'text_only' and t['table_no'] not in table_nos:
            require(str(t['table_no']) in unused and str(unused[str(t['table_no'])]).strip(), f'사용하지 않는 표 t{t["table_no"]}의 사유가 필요합니다.')

    def note(n):
        return {'note_id': notes[n]['evidence_id'], 'text': notes[n]['text']}
    cited = {notes[n]['evidence_id'] for n in notes}
    conditions, adjustments, base = [], [], None

    if calc == 'removal_ratio':
        category = spec.get('ratio_category')  # TASK-004B: one of the 8 classes of the 4-1-7 table, read from the PDF
        require((table_no is None if category is None else table_no == 1 and isinstance(category, str) and 'ratio_note' not in spec)
                and not spec.get('selectors') and not spec.get('roles') and not spec.get('conditions')
                and not spec.get('adjustments'), '철거 비율 규칙은 기준 설치 규칙과 주석(또는 표의 설비 분류)만 지정합니다.')
        require(con is not None, '기준 설치 규칙 조회가 필요합니다.')
        found = lookup(con, digest, spec.get('base_rule'))
        require(found, f'기준 설치 규칙이 등록·검토되지 않았습니다: {spec.get("base_rule")}')
        base_row, bp = found
        require(bp.get('extractor') == EXTRACTOR_VERSION, '기준 설치 규칙의 원문을 현재 추출기로 재검증·승인하세요.')
        pvc_crew = (bp['calculation_type'] == 'daily_crew' and bp['code'] in ('1-5-1', '1-5-2', '1-5-3')
                    and any(c['key'] == 'pipe_scope' for c in bp['conditions']) and compact(category) == '배관류')
        require(bp['phases'] == ['install'] and (bp['calculation_type'] == 'per_unit' or pvc_crew),
                '기준 규칙은 단위당 설치 또는 승인된 PVC 인력시공 작업조(배관류 적용 검토)여야 합니다.')
        if category is None:
            n = spec.get('ratio_note')
            require(disp.get(n) == 'removal_ratio', '철거 비율 주석 지정이 필요합니다.')
            k = classify_note(notes[n]['text'])
            require(bp['code'] in k['applies_to'], f'{bp["code"]}는 이 철거 비율의 대상 목록에 없습니다.')
            require(k['reuse'] is False, '재사용 조건을 해석할 수 없습니다.')
            ratios = [(None, k['percent'], notes[n]['evidence_id'])]
        else:
            listed = [classify_note(notes[m]['text'])['applies_to'] for m, d in disp.items() if d == 'removal_ratio']
            require(len(listed) == 1, '[주]⑥ 신설 대비 철거 비율 주석 처리 지정이 필요합니다.')
            require(bp['code'] not in listed[0], f'{bp["code"]}는 [주]⑥ 대상입니다. 신설의 50%(재사용 미고려)를 우선 적용하므로 비율표로 등록할 수 없습니다.')
            require(bp['division'].startswith('기계설비'), '4-1-7 비율표는 기계설비부문 설치품에만 연결합니다.')
            ratio_table=next((t for t in sec['tables'] if t['table_no']==1),None)
            require(ratio_table and ratio_table['status']=='complete', '철거율 표의 수치 근거가 불완전합니다.')
            row = [c for c in cells if c['table_no'] == 1 and c.get('calculation_status','ready')=='ready'
                   and c['row_path'] and re.sub(r'^\d+\.', '', compact(c['row_path'][-1])) == compact(category)]
            ratios = []
            for value, column in (('재사용 고려', '재사용을고려할경우'), ('재사용하지 않음', '재사용을고려안할경우')):
                hit = [c for c in row if compact(c['col_path'][0]) == '철거' and compact(c['col_path'][-1]) == column and c['unit'] == '%']
                require(len(hit) == 1, f"4-1-7 표에서 '{category}'의 {value} 철거율을 하나로 찾을 수 없습니다(표의 8개 분류 중 하나를 그대로 지정).")
                ratios.append((value, hit[0]['value'], hit[0]['evidence_id']))
            moved = [c for c in row if '이설' in compact(c['col_path'][-1])]
            require(len(moved) == 1, f"4-1-7 표에서 '{category}'의 이설 비율 칸을 찾을 수 없습니다.")
            require('removal_reuse' not in {s['key'] for s in bp['selectors']}, '기준 규칙의 선택 키가 철거 재사용 키와 겹칩니다.')
            # [주]① the reviewer names the individual removal standard (4-1-1~4-1-6) that covers a column; that column never
            # falls back to the general ratio, whether or not the individual standard is registered.
            rng = next((classify_note(notes[m]['text'])['range'] for m, d in disp.items() if d == 'specific_priority'), None)
            specific = spec.get('specific_removal', {})
            require(rng and isinstance(specific, dict) and set(specific) <= {v for v, _, _ in ratios}
                    and all(isinstance(x, str) and re.fullmatch(r'\d+-\d+-\d+', x) and in_code_range(x, *rng) for x in specific.values()),
                    '개별 해체 품셈 지정(specific_removal)은 재사용 구분 → [주]① 범위의 품셈번호여야 합니다.')
        lines = []
        with localcontext() as ctx:
            ctx.prec = 40
            for line in bp['lines']:
                for value, pct, cid in ratios:
                    if category is not None and value in specific:
                        continue
                    res = []
                    for r in line['resources']:
                        if r['kind'] != 'labor':
                            continue
                        # divide last: 1 × 60% ÷ 75 m/일 is exactly 0.008, not 0.0079…98 from rounding 1/75 first
                        factor = D(r['factor']) * D(pct) / 100 / (D(line['daily_output']) if pvc_crew else 1)
                        formula = f'{r["factor"]} ÷ {line["daily_output"]}m/일 ({line["output_cell"]})' if pvc_crew else r['factor']
                        res.append({**r, 'factor': plain(factor), 'base_factor': r['factor'],
                                    'derivation': f'{bp["code"]} 신설 {formula} × {pct}% ({cid}, {r["cell"]})'})
                    require(len(res) == len(line['resources']), '장비를 포함한 기준 규칙의 철거 비율은 지원하지 않습니다.')
                    lines.append({'select': line['select'] if value is None else {**line['select'], 'removal_reuse': value},
                                  'phase': 'remove', 'resources': res})
        selectors, unavailable, phases, quantity = bp['selectors'], bp['unavailable'], ['remove'], bp['quantity']
        if pvc_crew:
            quantity = {'unit': 'm', 'base_quantity': '1'}
        base = {'rule_key': bp['rule_key'], 'rule_id': base_row['rule_id'], 'payload_sha256': base_row['payload_sha256'],
                'code': bp['code'], 'title': bp['title'], 'ratio_percent': ratios[0][1] if category is None else None,
                'ratio_note': ratios[0][2] if category is None else None}
        if category is not None:
            selectors = selectors + [{'key': 'removal_reuse', 'label': '철거한 설비의 재사용 여부 (4-1-7 표의 철거 열)', 'kind': 'choice',
                                      'values': [v for v, _, _ in ratios]}]
            base.update(ratio_category=category, specific_removal=specific, ratio_percents={v: p for v, p, _ in ratios}, ratio_cells={v: c for v, _, c in ratios},
                        relocation_percent=moved[0]['value'], relocation_cell=moved[0]['evidence_id'])
            cited |= {c for _, _, c in ratios} | {moved[0]['evidence_id']}
        base_cells = {r['cell'] for line in bp['lines'] for r in line['resources']}
        if pvc_crew:
            base_cells |= {line['output_cell'] for line in bp['lines']}
            base_cells |= {i for c in bp['conditions'] if c['key'] == 'pipe_scope' for i in c['evidence_ids']}
        cited |= base_cells
        evidence_extra = {i: bp['evidence'][i] for i in base_cells}

        def auto(key, label, options, kinds):
            ids = [notes[m]['evidence_id'] for m, d in disp.items() if d in kinds]
            require(ids, f'{key} 조건의 원문 근거 주석이 없습니다.')
            conditions.append({'key': key, 'label': label, 'options': options, 'required': options[0], 'evidence_ids': ids})
        lo_hi = next((classify_note(notes[m]['text'])['range'] for m, d in disp.items() if d == 'specific_priority'), None)
        require(lo_hi, '개별 해체 품셈 우선 규정 주석이 필요합니다.')
        auto('specific_removal_standard', f'{lo_hi[0]}~{lo_hi[1]} 개별 해체 품셈 중 이 설비에 해당하는 항목이 있습니까?',
             ['해당 항목 없음', '해당 항목 있음'], ('specific_priority',))
        if category is None:
            auto('reuse', '철거한 설비를 재사용합니까?', ['재사용하지 않음', '재사용 고려'], ('removal_ratio',))
            auto('relocation', '철거만 합니까, 이설(재설치)합니까?', ['철거만', '이설 또는 재설치'], ('relocation',))
            if bp['code'] == '5-1-2':
                base_only = next((c for c in bp['conditions'] if c['key'].startswith('base_only_')), None)
                require(base_only and base_only['required'] == '가산 조건 없음',
                        '감압밸브장치의 가산 없는 신설 기본품을 먼저 검토·승인하세요.')
                conditions.append({**base_only, 'label': '철거 대상 감압밸브장치에 밸런스 파이프가 없습니까? 원문 기본품 적용 범위를 확인하세요.'})
                for nid in base_only['evidence_ids']:
                    evidence_extra[nid] = bp['evidence'][nid]
            title = f'{bp["title"].split("(" + chr(39))[0]} 대상의 철거 ({code} 주석 비율)'
        else:
            conditions.append({'key': 'equipment_category', 'label': f"철거 설비가 4-1-7 표의 '{category}'에 해당합니까? (분류가 불분명하면 보류)",
                               'options': ['해당', '불분명 또는 해당 아님'], 'required': '해당', 'evidence_ids': [c for _, _, c in ratios]})
            if pvc_crew:
                scope = next(c for c in bp['conditions'] if c['key'] == 'pipe_scope')
                conditions.append({'key': 'pipe_equivalence', 'label': '재질·접합 방식이 기준 PVC 설치품과 같고, 개별 해체품이 없어 배관류 유사 품목으로 적용할 수 있습니까?',
                                   'options': ['해당', '불분명 또는 해당 아님'], 'required': '해당',
                                   'evidence_ids': scope['evidence_ids'] + conditions[0]['evidence_ids']})
            if bp['code'] == '13-1-3':
                conditions.extend(c for c in bp['conditions'] if c['key'] == 'valve_independent')
            special = [notes[m]['evidence_id'] for m, d in disp.items() if d == 'separate_review' and '특수기기' in notes[m]['text']]
            require(special, '특수기기 별도 계상 주석([주]④)을 separate_review로 지정해야 합니다.')
            conditions.append({'key': 'special_equipment', 'label': '특수기기에 해당합니까? (특수기기는 별도 계상, 자동 계산 안 함)',
                               'options': ['해당 없음', '특수기기 해당 또는 확인 필요'], 'required': '해당 없음', 'evidence_ids': special})
            auto('relocation', f"철거만 합니까, 이설(재설치)합니까? (동일구내·인접장소 이설 {moved[0]['value']}%, 비인접 재설치는 설치품+철거품(재사용 고려): 자동 계산 미지원)",
                 ['철거만', '동일구내(인접장소) 이설', '비인접 장소 재설치'], ('relocation',))
            conditions[-1]['evidence_ids'].append(moved[0]['evidence_id'])
            title = f'{bp["title"].split("(" + chr(39))[0]} 대상의 철거 ({code} {category} 비율)'
        key = f'{division}:{code}@{bp["rule_key"]}'
        if bp['rule_key'] == '기계설비:13-3-1:parts':
            require(category == '보온재', '부속품 보온재는 4-1-7 보온재 분류만 적용합니다.')
            conditions.append({'key':'insulation_equivalence','label':'기존 부속품 보온재가 13-3-1 기본 보온 사양의 개당 설치 공량을 철거 기준으로 유사 적용할 수 있습니까? (설치 전용 Lagging 가산 제외)', 'options':['해당','불분명 또는 해당 아님'],'required':'해당','evidence_ids':[]})
            for c in bp['conditions']:
                if c['key']=='basic_spec':
                    conditions[-1]['evidence_ids'].extend(c['evidence_ids'])
                    evidence_extra.update({i:bp['evidence'][i] for i in c['evidence_ids']})
        if bp['code'] in ('13-1-3','13-3-1') and category is not None:
            reference = doc[824].get_text()
            require(digest == PDF_HASH and re.search(r'13-4-6\s+기계설비\s+철거\s+및\s+이설공사\s+[\s\S]{0,180}4-1-7', reference),
                    '13-4-6의 4-1-7 준용 문구를 확인할 수 없습니다.')
            if bp['code']=='13-1-3':
                key += ':' + compact(category)
            base['reference_pdf_page'] = 825
    else:
        if titled:
            import standard_pipe_layout
            reader = standard_pipe_layout.plant_valve_cells if code == '13-1-3' else standard_pipe_layout.plant_pump_cells
            tables = [t for t in sec['tables'] if t['table_no'] in table_nos]
            table_cells = reader(doc, tables, cells)
            t = {**tables[0], 'roles': {}}
            read = {c['evidence_id']: c for c in table_cells}
            ev = [read.get(e['evidence_id'], e) for e in ev]
        else:
            t = next((t for t in sec['tables'] if t['table_no'] == table_no), None)
            require(t and (pipe_profile or t['status'] == 'complete'), '지정한 표가 없거나 추출이 불완전합니다.')
            table_cells = [c for c in cells if c['table_no'] == table_no]
        if coating and code in ('11-2-4', '11-2-5'):
            table_cells = [c for c in table_cells if c['row_path'] and compact(c['row_path'][0]) == '철재면']
        valve_layout = code=='5-1-1' and division=='기계설비' and (page==731 or digest!=PDF_HASH) and table_no==1 and 'row_scope' in spec
        if valve_layout:
            from standard_pipe_layout import valve_cells
            ev = [e for e in ev if e['kind'] != 'cell']
            table_cells = valve_cells(doc, t, keep_dash='dash_not_counted' in spec)
            ev.extend(table_cells)
        if 'row_scope' in spec:
            require(calc == 'per_unit' and isinstance(spec['row_scope'], list) and spec['row_scope']
                    and all(isinstance(x, str) and x.strip() for x in spec['row_scope']), '단위당 품의 검토 행을 지정하세요.')
            scope = {compact(x) for x in spec['row_scope']}
            require(len(scope) == len(spec['row_scope']) and scope <= {compact(c['row_path'][-1]) for c in table_cells if c['row_path']},
                    '검토 행이 표의 원문 행과 일치하지 않습니다.')
            table_cells = [c for c in table_cells if c['row_path'] and compact(c['row_path'][-1]) in scope]
        dash_cells = []
        if 'dash_not_counted' in spec:  # TASK-010G: 5-1-1 15-50 mm only with a supervisor's own basis for reading '-' as not counted
            basis = spec['dash_not_counted']
            require(valve_layout and isinstance(basis, str) and len(basis.strip()) >= 10,
                    "보통인부 '-' 칸을 미계상으로 보는 감독자의 별도 근거(10자 이상)를 입력해야 합니다. 근거와 승인 전에는 15~50mm 행을 계산하지 않습니다.")
            dash_cells = [c for c in table_cells if c.get('dash')]
            require(dash_cells and all(c['col_path'][-1] == '보통인부' for c in dash_cells)
                    and {compact(c['row_path'][-1]) for c in dash_cells} == scope
                    and [r.get('match') for r in spec.get('roles', [])] == ['배관공'],
                    "'-' 해석 규칙은 보통인부 칸이 '-'인 원문 행만, 배관공 공량만으로 등록합니다.")
            table_cells = [c for c in table_cells if not c.get('dash')]
        roles = {} if pipe_profile or valve_layout else t.get('roles') or {}
        label_cols = sorted(int(k[1:]) for k, role in roles.items() if role == 'label')
        if t.get('panel_of'):  # TASK-008C evidence-v3: every value already carries the row labels of its own half
            per_half = {}
            for c in label_cols:
                per_half.setdefault(t['panel_of'].get(f'c{c}'), []).append(c)
            require(all(len(v) == 1 for k, v in per_half.items() if k != 'shared'),
                    '여러 단 행 이름의 좌우 2단 표는 지원하지 않습니다. 등록 보류.')
        elif any(roles.get(f'c{c - 1}') == 'value' for c in label_cols):  # TASK-004B: a label column after values = side-by-side halves ("좌우 2단"), e.g. 4-1-6
            require(not any(roles.get(f'c{c + 1}') == 'label' for c in label_cols), '여러 단 행 이름의 좌우 2단 표는 지원하지 않습니다. 등록 보류.')
            heads = t['header_paths']
            halves = [[tuple(heads.get(f'c{c}', [])) for c in range(a + 1, b)] for a, b in zip(label_cols, label_cols[1:] + [len(heads) + 1])]
            require(len({tuple(heads[f'c{c}']) for c in label_cols}) == 1 and all(h == halves[0] and h for h in halves),
                    '좌우 2단 표의 머리글이 같지 않아 단을 구분할 수 없습니다. 등록 보류.')
            resolved = {}
            for c in table_cells:
                col = int(re.search(r':c(\d+)$', c['evidence_id']).group(1))
                require(len(c['row_path']) == len(label_cols) and col > label_cols[0], f'{c["evidence_id"]}의 단(행 이름)을 정할 수 없습니다.')
                resolved[c['evidence_id']] = {**c, 'row_path': [c['row_path'][sum(x < col for x in label_cols) - 1]]}
            table_cells = [resolved[c['evidence_id']] for c in table_cells]
            ev = [resolved.get(e['evidence_id'], e) for e in ev]  # the reviewer sees the row label of the cell's own half
        if pipe_profile:
            unit, base_quantity, phases = 'm', None, ['install']
            from standard_pipe_layout import read_insulation_crew
            lines, selectors, source_cells = (read_insulation_crew if code == '3-1-1' else read_crew)(doc, t, code)
            ev.extend(source_cells)
            unavailable = []
            _, excluded, scope_note, expense_note, scope = pipe_profile
            require(disp.get(scope_note) == 'applicability', '배관 원문 적용 조건을 지정하세요.')
            label = (f'{scope}이며, 비고의 보정 조건(기계실·그루브조인트·비닐감기·마감재 미시공·PP Sheet 마감)이 없습니까?' if code == '3-1-1'
                     else f'{scope}에서 인력 시공하며 고소작업대 등 별도 보정이 없습니까?')
            conditions.append({'key': 'pipe_scope', 'label': label, 'options': ['해당', '다른 조건 또는 확인 필요'], 'required': '해당',
                               'evidence_ids': [notes[n]['evidence_id'] for n in (*excluded, scope_note, expense_note) if n]})
            if machine_room:
                conditions[-1]['label']=f'{scope}에서 기계실 외의 보정 조건(그루브조인트·비닐감기·마감재 미시공·PP Sheet 마감)이 없습니까?'
                evidence = notes[1]
                rates = re.findall(r'기계실은\s*시공량의\s*(\d+(?:\.\d+)?)%를\s*감한다',evidence['text'])
                require(len(rates)==1 and 0<D(rates[0])<100,'기계실 시공량 감산 근거를 확인할 수 없습니다.')
                adjustments.append({'key':'insulation_machine_room','label':'기계실이며 시공량 감산 원문을 대조했습니까?',
                                    'options':['근거 확인','확인 필요'],'when':'근거 확인','required':True,
                                    'type':'output_multiplier','multiplier':plain(1-D(rates[0])/100),
                                    'note_id':evidence['evidence_id'],'evidence':evidence['text']})
        elif calc=='daily_crew' and division=='공통' and code=='2-7-1':
            require(digest==PDF_HASH and page==103 and table_no==1 and t['basis']=='일당'
                    and spec.get('phase')=='install_remove' and 'phase_labels' not in spec
                    and (spec.get('quantity') or {}).get('unit')=='㎡',
                    '강관비계는 검증 원문의 설치·해체 합산 일당표만 연결합니다.')
            unit, base_quantity, phases = '㎡', None, ['install_remove']
            spec_lines = {**spec, 'phase_labels': {'install_remove': None}}
            lines, unavailable, selectors = table_lines(spec_lines,table_cells,calc,phases)
        elif calc == 'per_unit':
            require(spec.get('phase') in ('install', 'remove', 'install_remove'), '작업 구분(phase) 지정이 필요합니다.')
            unit, base_quantity = parse_basis(t['basis'])
            require(unit != '일', '일당 표는 daily_crew로 등록해야 합니다.')
            phases = [spec['phase']]
        else:
            require((t['basis'] or '').replace(' ', '') == '일당' and spec.get('phase') == 'by_row'
                    and set(spec.get('phase_labels') or {}) <= {'install', 'remove'} and spec.get('phase_labels'),
                    '일일 작업조 규칙은 일당 표와 설치/해체 행 지정이 필요합니다.')
            unit, base_quantity = (spec.get('quantity') or {}).get('unit'), None
            phases = list(spec['phase_labels'])
        if not pipe_profile and not (calc=='daily_crew' and division=='공통' and code=='2-7-1'):
            lines, unavailable, selectors = table_lines(spec, table_cells, calc, phases)
        if coating:
            require(unit == '㎡' and len(lines) == 1 and len(lines[0]['resources']) == 2
                    and all(r['kind'] == 'labor' for r in lines[0]['resources'])
                    and {r['name'] for r in lines[0]['resources']} == {'도장공', '보통인부'}
                    and 'combined_cost_hold' in disp.values(),
                    '원문 표에서 도장공·보통인부 단위와 비용 보류 근거를 확인해야 합니다.')
            label = ('철재면의 먼지·오염·부착물 제거이며, 인산염처리나 블라스트를 포함하지 않습니까?'
                     if code == '11-1-3' else
                     '수성페인트 롤러칠 1회이며, 비계 사용에 따른 별도 높이 할증이 없습니까?'
                     if code == '11-2-2' else
                     '철재면의 해당 도료·도장 방식으로 1회 작업하며, 비계 사용에 따른 별도 높이 할증이 없습니까?')
            conditions.append({'key':'paint_scope', 'label':label, 'options':['예', '아니오 또는 확인 필요'],
                               'required':'예', 'evidence_ids':[e['evidence_id'] for e in notes.values()]})
        if valve_insulation:
            require(unit=='개소' and phases==['install'] and {r['name'] for l in lines for r in l['resources']}=={'보온공','보통인부'},
                    '개소당 밸브 보온 직종과 단위를 확인할 수 없습니다.')
            attachment = notes[5]
            limits = re.findall(r'(\d+(?:\.\d+)?)%\s*범위\s*내에서\s*가산',attachment['text'])
            require(len(limits)==1 and '부착되어 있는 밸브' in attachment['text'] and '기계실' in notes[2]['text'], '밸브 부속과 기계실 조건의 원문을 확인할 수 없습니다.')
            conditions.append({'key':'valve_room','label':'기계실 보정이 없는 일반마감 밸브 보온입니까?',
                               'options':['해당','다른 조건 또는 확인 필요'],'required':'해당','evidence_ids':[notes[2]['evidence_id'],notes[3]['evidence_id']]})
            adjustments.append({'key':'valve_accessories','label':'원문에서 열거한 부속이 실제로 부착됐습니까?',
                                'options':['부속 확인','부속 없음','확인 필요'],'when':'부속 확인',
                                'type':'labor_surcharge','cap':limits[0],'note_id':attachment['evidence_id'],'evidence':attachment['text']})
        quantity = {'unit': unit, 'base_quantity': base_quantity}
        cited |= {r['cell'] for line in lines for r in line['resources']} | {l['output_cell'] for l in lines if 'output_cell' in l}
        evidence_extra = {}
        for c in spec.get('conditions', []):
            if 'limit' in c:  # TASK-006D: one numeric range of an applicability note; the number is read from the note
                require(set(c) == {'key', 'label', 'limit', 'notes'} and isinstance(c['label'], str) and c['label'].strip()
                        and re.fullmatch(r'[a-z][a-z0-9_]{0,30}', c['key']) and c['key'] not in RESERVED
                        and len(c['notes']) == 1 and disp.get(c['notes'][0]) == 'applicability', f'적용 범위 조건 형식 오류: {c.get("key")}')
                e = notes[c['notes'][0]]
                hit = [x for x in note_limits(e['text'])[0] if x['text'] == limit_text(c['limit'])]
                require(len(hit) == 1, f"{c['key']}: '{c['limit']}'은 {e['evidence_id']}에 적힌 수치 범위가 아닙니다.")
                conditions.append({'key': c['key'], 'label': c['label'], 'kind': 'limit', 'unit': hit[0]['unit'],
                                   'bounds': [list(b) for b in hit[0]['bounds']], 'required': hit[0]['required'],
                                   'source_text': hit[0]['text'], 'evidence_ids': [e['evidence_id']]})
                continue
            require(set(c) == {'key', 'label', 'options', 'required', 'notes'} and c['required'] in c['options'] and len(set(c['options'])) == len(c['options']) >= 2
                    and re.fullmatch(r'[a-z][a-z0-9_]{0,30}', c['key']) and c['key'] not in RESERVED, f'적용 조건 형식 오류: {c.get("key")}')
            require(c['notes'] and all(disp.get(n) == 'applicability' for n in c['notes']), f'{c["key"]} 조건은 적용성 주석을 근거로 해야 합니다.')
            conditions.append({'key': c['key'], 'label': c['label'], 'options': c['options'], 'required': c['required'],
                               'evidence_ids': [notes[n]['evidence_id'] for n in c['notes']]})
        if dash_cells:
            cited |= {c['evidence_id'] for c in dash_cells}
            conditions.append({'key': 'dash_reading', 'label': f"원문 보통인부 '-'(값 없음, 0으로 바꾸지 않음)를 미계상으로 보는 감독자 근거: {spec['dash_not_counted'].strip()} — 이 근거를 확인했습니까?",
                               'options': ['근거 확인', '확인 필요'], 'required': '근거 확인', 'evidence_ids': [c['evidence_id'] for c in dash_cells]})
        if titled and code == '13-1-3':  # 13-1-1 [주]① includes valve fitting and [주]② counts valve weight in the pipe weight
            conditions.append({'key': 'valve_independent', 'label': '이 밸브는 13-1-1 플랜트 배관 품(밸브류 취부 포함, 설치중량에 밸브 중량 포함)으로 계상하는 배관 구간과 별개인 독립 밸브 작업입니까?',
                               'options': ['독립 밸브 작업', '배관 구간에 포함 또는 확인 필요'], 'required': '독립 밸브 작업', 'evidence_ids': []})
        title = sec['title']
        key = f'{division}:{code}' + (':dash-15-50' if dash_cells else ':machine-room' if machine_room else '')

    # Every numeric range of an applicability note must be its own condition (all must hold); otherwise hold.
    for n, d in disp.items():
        if d == 'base_only':
            base_note = conditional_base_note(notes[n]['text'], notes.values())
            conditions.append({'key': f'base_only_{n}',
                               'label': '다음 원문 기본품 범위가 맞습니까? ' + base_note['text'],
                               'required': '가산 조건 없음', 'options': ['가산 조건 없음', '가산 조건 해당', '확인 필요'],
                               'evidence_ids': [base_note['evidence_id'], notes[n]['evidence_id']]})
        if d == 'optional_analogy':
            conditions.append({'key': f'analogy_{n}',
                               'label': '이번 작업은 원 품셈 작업입니까? 준용 근거 ' + notes[n]['text'],
                               'required': '원 품셈 작업', 'options': ['원 품셈 작업', '다른 작업에 준용', '확인 필요'],
                               'evidence_ids': [notes[n]['evidence_id']]})
        if d != 'applicability':
            continue
        limits, unreadable = note_limits(notes[n]['text'])
        nid = notes[n]['evidence_id']
        require(not unreadable, f'{nid}의 수치 범위를 해석할 수 없습니다({", ".join(unreadable)}). 조건을 완전히 표현할 수 없어 등록을 보류합니다.')
        for x in limits:
            count = sum(c.get('kind') == 'limit' and c['evidence_ids'] == [nid] and c['source_text'] == x['text'] for c in conditions)
            require(count == 1, f"{nid}의 적용 범위 '{x['required']}'에 대응하는 조건이 {'없습니다' if not count else '중복됩니다'}. "
                                '범위마다 조건을 하나씩 지정해야 하며, 표현할 수 없으면 등록할 수 없습니다.')

    used_notes = set()
    for a in spec.get('adjustments', []):
        require(set(a) == {'key', 'label', 'note', 'options', 'when'} and a['when'] in a['options'] and a['key'] not in RESERVED, '보정 형식 오류')
        n, d = a['note'], disp.get(a['note'])
        require(d in ('output_multiplier', 'labor_surcharge'), '보정은 시공량 보정 또는 품 할증 주석이어야 합니다.')
        require(n not in used_notes, '같은 원문 규정을 두 번 보정할 수 없습니다.')
        used_notes.add(n)
        item = {'key': a['key'], 'label': a['label'], 'options': a['options'], 'when': a['when'], 'type': d,
                'note_id': notes[n]['evidence_id'], 'evidence': notes[n]['text']}
        if d == 'output_multiplier':
            require(calc == 'daily_crew', '시공량 보정은 일일 작업조 규칙에만 적용합니다.')
            item['multiplier'] = classify_note(notes[n]['text'])['multiplier']
        else:
            item['percent'] = surcharge_percent(notes[n]['text'])
        adjustments.append(item)
    require(used_notes == {n for n, d in disp.items() if d in ('output_multiplier', 'labor_surcharge')}, '보정 주석이 보정 항목에 연결되지 않았습니다.')
    keys = [x['key'] for x in conditions + adjustments + selectors]
    require(len(set(keys)) == len(keys), '조건·보정·선택 키가 중복됩니다.')

    expenses, tool_phases = [], set()
    for n, d in disp.items():
        if d == 'labor_percentage':
            require(not tool_phases & set(phases), '같은 작업에 공구손료 비율이 두 번 지정됐습니다(중복 계상).')
            tool_phases |= set(phases)
            rate = manual_rate(notes[n]['text']) if pipe_profile and n == pipe_profile[3] else D(classify_note(notes[n]['text'])['percent'])
            expenses.append({'id': f'{code}-n{n}', 'kind': 'labor_cost_percentage', 'phases': phases,
                             'rate': plain(rate / 100), 'evidence': notes[n]['text'], 'note_id': notes[n]['evidence_id']})
        elif d == 'separate_cost_decision':
            expenses.append({'id': f'{code}-n{n}', 'kind': 'separate_cost_decision', 'phases': phases,
                             'evidence': notes[n]['text'], 'note_id': notes[n]['evidence_id']})
        elif d == 'combined_cost_hold':
            expenses.append({'id': f'{code}-n{n}', 'kind': d, 'phases': phases,
                             'evidence': notes[n]['text'], 'note_id': notes[n]['evidence_id']})

    applicability = [notes[n]['evidence_id'] for n, d in disp.items() if d == 'applicability']
    asked = f"철거 대상이 '{base['title']}'의 설비에 해당합니까?" if base else f"작업 대상이 '{title}' 적용 범위에 해당합니까?"
    conditions.insert(0, {'key': 'target_confirm', 'label': asked,
                          'options': ['해당', '해당 아님'], 'required': '해당', 'evidence_ids': applicability})
    snapshot = dict(evidence_extra)
    by_id = {**{e['evidence_id']: e for e in ev}, **unit_reviews}
    for i in sorted(cited - set(snapshot)):
        e = by_id[i]
        snapshot[i] = ({'kind': 'note', 'pdf_page': e['pdf_page'], 'text': e['text']} if e['kind'] == 'note' else
                       {'kind': 'cell', 'pdf_page': e['pdf_page'], 'value': e['value'], 'unit': e['unit'],
                        'row_path': e['row_path'], 'col_path': e['col_path']})
        if (pipe_profile or (code == '5-1-1' and 'row_scope' in spec)) and e['kind'] == 'cell' and e.get('bbox'):
            snapshot[i]['bbox'] = e['bbox']
        if e.get('unit_review_sha256'):
            snapshot[i].update(unit_review_sha256=e['unit_review_sha256'], bbox=e['bbox'])
    return {'schema': 'rule-payload-v1', 'rule_key': key, 'document_hash': digest, 'extractor': EXTRACTOR_VERSION,
            'excerpt_sha256': sec['excerpt_sha256'], 'spec_sha256': sha(spec), 'definition': spec, 'division': ev[0]['division'],
            'chapter': ev[0]['chapter'], 'code': code, 'page': page, 'title': title,
            'pages': sorted({s['pdf_page'] for s in snapshot.values()} |
                            ({base['reference_pdf_page']} if base and 'reference_pdf_page' in base else set())),
            'calculation_type': calc, 'phases': phases,
            'quantity': quantity, 'selectors': selectors, 'unavailable': unavailable, 'conditions': conditions,
            'lines': lines, 'adjustments': adjustments, 'expenses': expenses,
            'includes': [note(n) for n, d in disp.items() if d == 'includes'],
            'separate_review': [note(n) for n, d in disp.items() if d == 'separate_review']
                               + ([note(6)] if pipe_profile and code == '1-1-2' else []),
            'dispositions': {notes[n]['evidence_id']: d for n, d in disp.items()},
            'info_reasons': spec.get('info_reasons', {}), 'unused_tables': unused, 'base_rule': base, 'evidence': snapshot}


def open_registered(pdf, document_hash=PDF_HASH):
    data = Path(pdf).read_bytes()
    require(hashlib.sha256(data).hexdigest() == document_hash, '등록 PDF와 다른 파일입니다.')
    return fitz.open(stream=data, filetype='pdf')


def preview(con, pdf, index_path, spec, document_hash=PDF_HASH):
    with open_registered(pdf, document_hash) as doc, closing(sqlite3.connect(index_path)) as index:
        require(index.execute('SELECT 1 FROM metadata WHERE hash=?', (document_hash,)).fetchone(), '검색 색인의 원문이 다릅니다.')
        payload = build(doc, index, document_hash, spec, con)
        if document_hash != PDF_HASH:
            from source_registry import validate_rule_evidence
            validate_rule_evidence(doc, index, spec, payload)
    return payload, sha(payload)


def approve(con, pdf, index_path, spec, reviewer, checked_ids, confirm_sha256, ai_draft_id=None, note='', document_hash=PDF_HASH):
    """Register a new revision. The payload is rebuilt from the PDF here, so only source-verified data is stored."""
    payload, digest_sha = preview(con, pdf, index_path, spec, document_hash)
    require(isinstance(reviewer, str) and reviewer.strip(), '검토자 이름이 필요합니다.')
    require(confirm_sha256 == digest_sha, '확인한 해시가 현재 원문에서 만든 규칙과 다릅니다. verify를 다시 실행하세요.')
    missing = sorted(set(payload['evidence']) - set(checked_ids or []))
    require(not missing, '검토자가 확인하지 않은 근거가 있습니다: ' + ', '.join(missing[:8]))
    if ai_draft_id is not None:
        r = con.execute("SELECT codes_json FROM reviewed_rules WHERE draft_id=? AND document_hash=?", (ai_draft_id, document_hash)).fetchone() \
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='reviewed_rules'").fetchone() else None
        require(r and payload['code'] in json.loads(r[0]), '사람 검토를 통과한 같은 문서·품셈의 AI 초안만 근거로 연결할 수 있습니다.')
    latest = lookup(con, document_hash, payload['rule_key'])
    require(not latest or latest[0]['payload_sha256'] != digest_sha, '같은 내용의 규칙이 이미 최신 개정으로 등록되어 있습니다.')
    revision = latest[0]['revision'] + 1 if latest else 1
    prefix = document_hash[:12] if document_hash == PDF_HASH else document_hash
    rule_id = f"rule:{prefix}:{payload['rule_key']}:r{revision}"
    with con:
        con.execute('INSERT INTO standard_rules VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    (rule_id, document_hash, payload['rule_key'], revision, 'reviewed_verified', dumps(payload), digest_sha,
                     reviewer.strip(), stamp(), dumps(sorted(checked_ids)), ai_draft_id, note))
    return rule_id


# ---------------------------------------------------------------- calculation (common processors, no AI)

def scope_problems(work_name, p, phases, work_scope=None):
    from work_intent import FACILITY_MESSAGE, classify, is_facility, scope_issue, states_reuse
    n = norm(work_name)
    intent = classify(work_name, work_scope)
    install, remove = intent in ('install','both'), intent in ('remove','both')
    out = []
    scaffold = p['division'].startswith('공통') and p['code'].startswith('2-7-')
    if issue := scope_issue(work_name, work_scope, scaffold):
        out.append(issue)
    if p['code']=='4-6-7' and is_facility(work_name):
        out.append(FACILITY_MESSAGE)
    if p['code']=='9-1-2' and any(w in n for w in ('도장','녹막이','방청','바탕만들기')):
        out.append('잡철물 설치와 표면처리·도장은 작업명과 물량을 분리해 각각 원문을 적용하세요.')
    if p['division'].startswith('건축') and p['code'] in COATING_PAGES:
        if compound_coating(work_name):
            out.append('바탕만들기와 도장을 각각 품으로 나누고 물량과 적용 품셈을 따로 확인하세요.')
        primer = any(token in n for token in ('녹막이','방청'))
        finish = any(token in n for token in ('유성페인트','유성도료','마감도장'))
        if (primer and finish or primer and p['code'] in ('11-2-4','11-2-5')
                or finish and p['code']=='11-2-6'):
            out.append('철재면 녹막이와 유성 마감의 도료·작업 범위를 확인하세요. 두 작업은 각각의 품으로 검토하세요.')
        surface = re.sub(r'배관(?:지지대|가대|행거)(?:의)?철재면', '철재면', n)
        if p['code'] == '11-2-2':
            if any(token in surface for token in ('배관','내열','내화','뿜칠','유성','녹막이','방청','붓칠','2회','3회','두번')):
                out.append('11-2-2는 수성페인트 롤러칠 1회 품입니다. 도료, 공법과 칠 횟수의 원문을 확인하세요.')
        elif any(token in surface for token in ('배관','내열','내화','뿜칠','블라스트','인산염','콘크리트','목재')):
            out.append('선택한 철재면 도장 공량 범위와 다릅니다. 해당 표면과 시공방법의 원문을 확인하세요.')
        if p['code'] in ('11-2-4','11-2-6') and '롤러' in n or p['code'] == '11-2-5' and '붓칠' in n:
            out.append('작업명에 적힌 도장 방법이 선택한 표와 다릅니다.')
    valve = p['code'] == '5-1-1' or (p.get('base_rule') or {}).get('code') == '5-1-1'
    if valve and any(w in n for w in ('플랜트', '압력조절', '감압', '안전밸브', '액추에이터','알람밸브','경보밸브')):
        out.append('일반 밸브 적용 범위가 아닙니다. 플랜트·특수 밸브는 연결 형식, 구경, 압력 및 원문 근거를 별도로 확인하세요.')
    if ((p['division'],p['code'])==('기계설비','5-1-2') or (p.get('base_rule') or {}).get('code')=='5-1-2') and '감압밸브장치' not in n:
        out.append('감압밸브장치 전체에 해당하는 작업 범위를 확인하세요. 밸브 본체만 작업하는 경우 별도 근거가 필요합니다.')
    if (p['division'],p['code'])==('기계설비','10-2-1') and not any(w in n for w in ('알람밸브','경보밸브장치')):
        out.append('스프링클러 알람밸브 조립·설치 범위를 확인하세요.')
    if (p['code'] == '13-1-3' or (p.get('base_rule') or {}).get('code') == '13-1-3') and any(w in n for w in ('일반밸브', '콕', '감압', '안전밸브', '스팀트랩')):
        out.append('플랜트 밸브 취부(13-1-3) 규칙입니다. 일반·특수 밸브는 해당 원문 품셈을 따로 확인하세요.')
    if p['code'] == '13-1-1' and any(w in n for w in ('기계실', '매설', '합금', '스테인', 'alloy', 'sus', '동관', 'pvc')):
        out.append('작업명의 재질·위치가 13-1-1 SCH#40 탄소강관 옥내·옥외 배관 범위와 다릅니다(보정 미지원).')
    if p['code'] == '4-1-1' and p['division'].startswith('유지관리') and any(w in n for w in ('pvc', '염화비닐', '플라스틱')):
        out.append('4-1-1 배관 해체 표에는 강관·동관만 있습니다. PVC 철거율은 확인할 수 없습니다.')
    if remove and states_reuse(work_name) and (p['code']=='4-1-1' and p['division'].startswith('유지관리')
            or p['code']=='4-1-7' and (p.get('base_rule') or {}).get('code')=='5-1-1'):
        out.append('작업명에 재사용이 명시돼 있습니다. 비재사용 철거품을 적용할 수 없습니다. 적용할 원문 또는 별도 견적 근거를 검토하세요.')
    if any(c['key'] == 'pipe_equivalence' for c in p['conditions']) and any(w in n for w in ('강관', '동관')):
        out.append('강관·동관 절단 해체에는 개별 품셈 4-1-1을 우선 검토합니다. PVC 유사 품목 철거율은 적용할 수 없습니다.')
    # TASK-010G: judge the work itself. '정비' as the project context of an explicit installation or removal is allowed;
    # disassembly, overhaul, repair, part or seal replacement, or maintenance with no install/remove action is held.
    strong = any(w in n for w in ('분해', '오버홀', '수리', '부품교체', '부품수리')) or ('씰' in n and '교체' in n)
    activity = re.sub(r'(?<![가-힣])(?:정비동|정비편의시설)(?=$|[\s,.:·/()])', '', work_name)
    if strong or ('정비' in norm(activity) and classify(work_name) not in ('install','remove','both')):
        out.append('분해·정비·부품 교체 작업은 설치·철거 품으로 대체하지 않습니다. 별도 근거나 직접견적이 필요합니다.')
    if p['code'] == '13-5-12' and any(w in n for w in ('급수', '소방', '배수', '집수정', '설비용')):
        out.append('각종 설비용 펌프는 [기계설비부문] 4-1 펌프 품을 적용합니다(13-5-12 [주]⑧).')
    if p['code'] == '4-1-1' and p['division'].startswith('기계설비') and '플랜트' in n:
        out.append('4-1-1은 급수·소방펌프의 옥내 인력 설치 기준입니다. 플랜트 펌프는 13-5-12를 검토하세요.')
    if p['code'] == '3-1-1' and (any(w in n for w in ('그루브','비닐','함석','유리면','글라스울','밸브')) or
                               ('기계실' in n and not p['rule_key'].endswith(':machine-room'))):
        out.append('작업명의 위치·마감·재질이 선택한 3-1-1 직관 보온 규칙 범위와 다릅니다.')
    if p['code']=='3-2-1' and ('밸브' not in n or '보온' not in n or any(w in n for w in ('기계실','플랜트','글라스울','유리면','함석'))):
        out.append('이 규칙은 기계실 보정을 제외한 기계설비 일반마감 밸브 보온에 한정합니다.')
    if any(c['key'] in ('pipe_scope', 'pipe_equivalence') for c in p['conditions']) and p['code'] != '3-1-1':
        pipe_code = (p.get('base_rule') or {}).get('code', p['code'])
        incompatible = ('고소작업대', '옥외', '암거', '기계실', '화장실', '매설')
        incompatible += ('pvc', '염화비닐', '동관', '나사', '그루브') if pipe_code == '1-1-2' else ('강관', '동관', '용접')
        if p['code']=='4-1-7' and pipe_code in ('1-5-1','1-5-2','1-5-3') and '밸브' in n:
            out.append('PVC 배관 철거 기준입니다. 밸브 철거는 대상 설비에 맞는 기준 설치품을 검토하세요.')
        incompatible += {'1-5-1': ('고무링', '캡조임', '고강도'), '1-5-2': ('접착', '고강도'),
                         '1-5-3': ('접착', '일반pvc')}.get(pipe_code, ())
        if p['code']=='1-1-2' and p['division'].startswith('기계설비') and any(w in n for w in ('기계실','보일러실','펌프실')):
            out.append('작업명에 보일러실·기계실·펌프실 계열 장소가 표시되어 있습니다. 배관 구간의 실제 시공 위치를 도면과 확인하세요. '
                       'PDF 702쪽 비고의 기계실 배관은 시공량 −23% 대상입니다. 현재 일반배관 규칙으로는 확정할 수 없습니다.')
        elif any(w in n for w in incompatible):
            out.append('작업명에 표시된 재질·접합 방식 또는 작업 조건이 인력시공 배관 규칙의 범위와 다릅니다.')
    if any(w in n for w in ('하지않', '제외', '미설치')):
        out.append('작업명에 제외·부정 표현이 있어 적용 범위를 확정할 수 없습니다.')
    if p['phases'] == ['install_remove'] and install != remove:
        out.append('설치·해체 합산 품입니다. 한쪽 작업만 나누어 계산할 수 없습니다.')
    elif p['calculation_type'] == 'daily_crew':
        if (install and not remove and 'remove' in phases) or (remove and not install and 'install' in phases):
            out.append('작업명의 설치·해체 범위와 선택한 작업 구분이 다릅니다.')
    elif p['phases'] == ['install'] and remove:
        out.append('설치 규칙입니다. 해체·철거는 별도 품으로 입력하세요.')
    elif p['phases'] == ['remove'] and (install or not remove):
        out.append('해체(철거) 규칙입니다. 작업명에는 해체 또는 철거 작업만 적으세요.')
    return out


def _number(value):
    try:
        return decimal(value)
    except ValueError:
        return None


def scope_parts(payload, condition):
    key = condition['key']
    code, definition = payload['code'], payload.get('definition', {})
    if key=='pipe_scope' and definition.get('manual_pipe_crew') is True:
        if code=='3-1-1':
            steps = [('material','고무발포 또는 발포폴리에틸렌 보온재이고 지정 일반마감인가요?',
                      '보온 일람표의 보온재와 마감 시방의 PVC보온테이프·알루미늄 밴드 표기를 확인하세요.'),
                     ('location','이 규칙이 지정한 작업 장소인가요?',
                      '평면도의 실 이름을 확인하세요. 기계실 여부는 선택한 품셈의 원문과 대조하세요.'),
                     ('adjustment','그루브조인트·비닐감기·마감재 미시공·PP Sheet 보정이 없는 일반 구간인가요?',
                      '배관 접합 상세와 마감 시방에서 별도 보정에 해당하는 항목을 확인하세요.')]
            steps[1] = (steps[1][0], '기계실에서 작업하나요?' if definition.get('insulation_machine_room') else '기계실 외 구간에서 작업하나요?', steps[1][2])
        else:
            from standard_pipe_layout import PROFILES
            scope = PROFILES[code][-1]
            method = scope.split(' 옥내')[0] + (', '+scope.split(', ')[-1] if ', ' in scope else '')
            area = '기계실·화장실·옥외 암거를 제외한 옥내 일반배관인가요?' if code=='1-1-2' else '옥내 일반배관인가요?'
            steps = [('method',f'{method} 조건과 일치하나요?',
                      '배관 일람표에서 관종을, 접합 상세도나 시방서에서 용접·접착제·고무링 등 접합 방식을 확인하세요.'),
                     ('location',area,'평면도 또는 배관 배치도에서 구간과 설치 장소를 확인하세요.'),
                     ('adjustment','인력으로 시공하며 고소작업대 등 별도 보정이 없는 작업인가요?',
                      '작업계획서의 시공 방법과 투입 장비를 확인하세요.')]
    elif key=='pipe_equivalence':
        steps = [('method','재질과 접합 방식이 기준 PVC 설치품과 같나요?',
                  '기존 배관 일람표와 접합 상세도를 기준 설치품의 범위와 대조하세요.'),
                 ('priority','개별 해체품이 없고 배관류 유사 품목으로 적용할 근거가 있나요?',
                  '철거 품셈의 작업 대상과 예외 주석을 확인하고 유사 적용 판단 근거를 남기세요.')]
    else:
        return []
    return [{**condition,'key':key+'_'+suffix,'label':label,'guide':guide} for suffix,label,guide in steps]


def evaluate_rule(con, digest, work_name, answers):
    """Same result contract as db_engine.evaluate, produced from a registered rule only."""
    key = answers.get('rule_key')
    latest = con.execute('SELECT latest_status FROM documents WHERE sha256=?', (digest,)).fetchone()[0]
    out = {'status': 'review_required', 'document_hash': digest, 'record_id': None, 'rule_id': None, 'code': None, 'division': None,
           'standard_title': None, 'source_pdf_pages': [], 'questions': [], 'question_schema': [], 'blockers': [], 'resources': [],
           'cost_questions': [], 'cost_status': 'unresolved', 'total_cost': None, 'includes': [], 'separate_review': [],
           'pending_cost_rules': [], 'rule_provenance': [], 'engine_version': ENGINE, 'latest_status': latest,
           'note': '검토·등록된 규칙의 시험 계산. 공식 설계 승인 아님.'}
    found = lookup(con, digest, key)
    if not found:
        out['blockers'] = ['검토·승인되어 등록된 계산 규칙이 없습니다(미등록, 다른 문서 버전 또는 미검토 AI 초안은 계산에 사용할 수 없음).']
        return out
    row, p = found
    questions, blockers, schema = out['questions'], out['blockers'], out['question_schema']
    if p.get('extractor') != EXTRACTOR_VERSION:
        blockers.append('원문 표의 값 누락 검사 방식이 바뀌었습니다. 새 계산에 사용하려면 원문 근거를 다시 검증·승인하세요.')
    if digest != PDF_HASH:
        from source_registry import SOURCE_REVIEW_VERSION
        if p.get('candidate_evidence',{}).get('extractor') != SOURCE_REVIEW_VERSION:
            blockers.append('원문 추출기가 바뀌었습니다. 규칙의 근거를 재검증하세요.')
    # TASK-006A: a design keeps the revision its user chose; a newer one is never applied silently.
    pinned = answers.get('rule_id')
    if pinned and pinned != row['rule_id']:
        blockers.append(f"설계에서 선택한 규칙 개정({str(pinned).rsplit(':', 1)[-1]})과 최신 승인 개정(r{row['revision']})이 다릅니다. 변경 내용을 확인하고 다시 선택하세요.")
    elif pinned and answers.get('rule_revision') is not None and (type(answers['rule_revision']) is not int or answers['rule_revision'] != row['revision']):
        blockers.append('선택한 규칙 ID와 개정 번호가 다릅니다. 등록 규칙을 다시 선택하세요.')
    elif not pinned and answers.get('_require_pin') is True:
        blockers.append('설계 초안에 규칙 개정이 정해지지 않았습니다. 등록 규칙 목록에서 적용할 규칙을 선택하세요.')
    if p['base_rule']:  # the ratio rule froze its base values: a revised base must be reviewed again here too
        current = lookup(con, digest, p['base_rule']['rule_key'])
        if not current or current[0]['rule_id'] != p['base_rule']['rule_id'] or current[1].get('extractor') != EXTRACTOR_VERSION:
            blockers.append(f"기준 설치 규칙({p['base_rule']['rule_key']})이 개정되었습니다. 이 철거 규칙을 다시 검증·승인해야 합니다.")

    conditions = []
    for condition in p['conditions']:
        parts = scope_parts(p,condition)
        legacy_answer = answers.get(condition['key']) == condition['required']
        use_parts = any(part['key'] in answers for part in parts) or answers.get('_ui_structured_scope') and not legacy_answer
        conditions.extend(parts if parts and use_parts else [condition])
    references = {c['key']: c.get('evidence_ids', []) for c in conditions}
    guides = {c['key']:c['guide'] for c in conditions if 'guide' in c}
    references.update({a['key']: [a['note_id']] for a in p['adjustments'] if a.get('note_id')})
    for key in ('valve_review_rate','valve_review_basis'):
        references[key]=[a['note_id'] for a in p['adjustments'] if a.get('cap') and a.get('note_id')]
    if p.get('rule_key') == '기계설비:9-1-2':
        references['install_type'] = [nid for nid, reason in p['info_reasons'].items() if reason.startswith('설치 유형')]

    def ask(k, label, options=None, kind=None, valid=False):
        q = {'key': k, 'label': label, 'kind': kind or ('select' if options else 'number'), 'options': options}
        q['source_ids'] = references.get(k, [])
        if k in guides:q['guide']=guides[k]
        notes = [p['evidence'].get(nid) for nid in references.get(k, [])]
        q['source_notes'] = [{'page': n['pdf_page'], 'text': n['text']} for n in notes if n and n.get('kind') == 'note']
        schema.append(q)
        if not valid:
            questions.append(q)

    def choose(k, label, options):
        v = answers.get(k)
        ok = isinstance(v, str) and v in options
        ask(k, label, options, valid=ok)
        return v if ok else None

    def number(k, label, unit='', bounds=None, allow_zero=False):
        raw=answers.get(k)
        v = D(0) if allow_zero and raw=='0' else _number(raw)
        ask(k, label, valid=v is not None)
        schema[-1]['numeric']={'unit':unit,'bounds':bounds or [('>','0')]}
        return v

    def reject(field, message):
        blockers.append(message)
        out.setdefault('question_issues',[]).append({'field':field,'message':message})
        row = next(q for q in schema if q['key']==field)
        if row not in questions:
            questions.append(row)

    if answers.get('_ui_routing_hold') is True:
        blockers.append('자동 품셈 연결 보류: 작업명이 다른 검증 품셈 경로에도 해당합니다. 작업명 또는 규칙 선택을 확인하세요.')
    for c in conditions:
        if c.get('kind') == 'limit':  # the person enters the actual value; the program compares it with the source range
            allow_zero=any(op=='>=' and D(value)==0 for op,value in c['bounds']) and within(c,0)
            lower=[('>=','0')] if allow_zero else [('>','0')]
            v = number(c['key'], f"{c['label']} (실제 값, {c['unit']})",c['unit'],lower+c['bounds'],allow_zero)
            if v is not None and not within(c, v):
                message=f"적용 조건 밖: {c['label']} · 입력 {plain(v)}{c['unit']}, 원문 범위 {c['required']}"
                reject(c['key'],message)
            continue
        v = choose(c['key'], c['label'], c['options'])
        if v is not None and v != c['required']:
            message=f"적용 조건 밖: {c['label']} · 답변 {v}. 해당 작업조건의 별도 원문이나 산정 근거를 확인하세요."
            reject(c['key'],message)
    special = answers.get('special')
    valid = (isinstance(special, list) and bool(special) and all(v in SPECIAL for v in special) and len(set(special)) == len(special)
             and not (('해당 없음' in special or '확인 필요' in special) and len(special) != 1) and '확인 필요' not in special)
    ask('special', '특수 작업조건 확인(해당 없음/확인 필요는 단독 선택)', SPECIAL, 'multi', valid)
    general_manual_weld = (p['code']=='1-1-2' and p['division'].startswith('기계설비') and p['document_hash']==PDF_HASH
                           and p.get('definition',{}).get('manual_pipe_crew') is True)
    allowed_general = general_manual_weld and valid and set(special) <= {'설비 사용 중단', '협소작업'}
    if valid and special != ['해당 없음'] and not allowed_general and any(c['key'] == 'pipe_scope' for c in p['conditions']):
        blockers.append('이 배관 작업조는 특수조건 없는 옥내 일반 인력시공에 한정합니다.')

    phases = p['phases']
    if p['calculation_type'] == 'daily_crew' and len(phases) > 1:
        v = choose('phase', '설치/해체 범위', ['install', 'remove', 'both'])
        phases = [] if v is None else p['phases'] if v == 'both' else [v]
    blockers.extend(scope_problems(work_name, p, phases, answers.get('work_scope')))
    if p['code']=='9-1-2' and '그레이팅' in norm(work_name) and '기성' in norm(work_name) and answers.get('install_type') not in (None,'','제품 설치'):
        blockers.append('기성 그레이팅은 제품 설치 열과 감독자의 유사 적용 근거를 확인하세요.')

    chosen = {}
    plant_valve = p['code']=='13-1-3' or (p.get('base_rule') or {}).get('code')=='13-1-3'
    for s in p['selectors']:
        values = s['values']
        if plant_valve and chosen.get('valve_type') and s['key'] in ('size_mm','pressure'):
            applicable = [line['select'] for line in p['lines']
                          if line['select'].get('valve_type') == chosen['valve_type']
                          and (s['key']=='size_mm' or not chosen.get('size_mm') or line['select'].get('size_mm')==chosen['size_mm'])]
            available = {row.get(s['key']) for row in applicable}
            values = [value for value in values if value in available]
        if s['kind'] == 'choice':
            v = choose(s['key'], s['label'], values)
            if v is not None:
                chosen[s['key']] = v
            continue
        unit='mm' if s['kind']=='size' else upto(s['values'][0])[1] if s['kind']=='upto' else 'm'
        if s['kind']=='size':
            ranges=[label_range(label) for label in values]
            low=min(lo for lo,_ in ranges) if all(lo is not None for lo,_ in ranges) else None
            bounds=([('>=',plain(low))] if low is not None else [('>','0')])+[('<=',plain(max(hi for _,hi in ranges)))]
        else:
            bounds=[('>',min((lo for lo,_ in s['bounds'].values()),key=D)),('<=',max((hi for _,hi in s['bounds'].values()),key=D))]
        v = number(s['key'], s['label'], unit, bounds)
        if plant_valve and s['key'] == 'size_mm':
            schema[-1]['numeric']['source_rows'] = [f'{label.removesuffix("이하")} mm 이하' if label.endswith('이하')
                                                   else f'{label} mm' for label in values]
        if v is None:
            continue
        if s['kind'] == 'size':
            hit = [label for label in values if covers(label_range(label), v)]
            if len(hit) != 1:
                reject(s['key'],f"{p['code']} 표에 없는 규격 {plain(v)}{unit}: 보간·외삽·인접 행 대체 금지. 등록 규격({values[0]} ~ {values[-1]})을 대조하거나 별도 산정하세요.")
                continue
        else:
            hit = [label for label, (lo, hi) in s['bounds'].items() if D(lo) < v <= D(hi)]
            if len(hit) != 1:
                reject(s['key'],f"{p['code']} 표의 구간 밖 {plain(v)}{unit}입니다. 규격과 단위를 다시 확인하거나 별도 산정하세요.")
                continue
        chosen[s['key']] = hit[0]
    individual = ((p['base_rule'] or {}).get('specific_removal') or {}).get(chosen.get('removal_reuse'))
    if individual:
        blockers.append(f"{individual} 개별 해체 품셈을 우선 적용합니다(4-1-7 [주]①). 그 규칙을 등록·선택해 계산하세요. 일반 철거율로 대체하지 않습니다.")
    if p['code'] == '4-1-1' and p['division'].startswith('유지관리') and chosen.get('pipe_material'):
        other = '동관' if chosen['pipe_material'] == '강관' else '강관'
        if other in norm(work_name):
            blockers.append('작업명과 개별 해체품에서 선택한 관 재질이 다릅니다.')

    quantities = {}
    for ph in phases:
        k = f'{ph}_qty' if p['calculation_type'] == 'daily_crew' and ph!='install_remove' else 'rule_qty'
        quantities[ph] = number(k, f"{PHASE_NAMES[ph]} 물량({p['quantity']['unit']})",p['quantity']['unit'])

    triggered = []
    for a in p['adjustments']:
        if any(chosen.get(k) != v for k, v in a.get('only_for', {}).items()):
            continue
        v = choose(a['key'], a['label'], a['options'])
        if a.get('cap'):
            if v=='확인 필요':blockers.append('밸브 부속 적용 여부를 원문과 대조하세요.')
            if v==a['when']:
                rate=number('valve_review_rate',f"검토한 부속품 할증률 (%, {a['cap']} 이하)",'%', [('>','0'),('<=',a['cap'])])
                basis=answers.get('valve_review_basis')
                known=bool(isinstance(basis,str) and basis.strip())
                ask('valve_review_basis','확인한 부속품과 할증률을 선택한 근거',kind='text',valid=known)
                if rate is not None and rate>D(a['cap']):blockers.append('검토한 할증률이 밸브 부속품 원문 상한을 초과합니다.')
                if rate is not None and rate<=D(a['cap']) and known:
                    triggered.append({**a,'percent':plain(rate)})
            continue
        if v == a['when']:
            triggered.append(a)
        elif a.get('required') and v is not None:
            blockers.append(f"시공량 감산 조건을 원문과 대조하세요({a['note_id']}).")
    on = {a['key'] for a in triggered}
    for a in triggered:  # TASK-010G: a correction limited to one table column, or excluding another correction
        if on & set(a.get('conflicts') or []):
            blockers.append(f"{a['label']}: 함께 적용할 수 없는 보정이 같이 선택됐습니다({a['note_id']}).")

    formula_x = None
    if any(r.get('formula') for l in p['lines'] for r in l['resources']):  # TASK-011C 13-3-1 [주]⑨: X and V from reviewed volume rows
        rows = answers.get('quantity_rows') if isinstance(answers.get('quantity_rows'), dict) else {}
        xs = {D(str(x.get('thickness_mm'))) for x in rows.get('rows', [])} if rows.get('kind') == 'insulation_volume' else set()
        if len(xs) != 1:
            blockers.append('91㎜ 이상 관 보온은 실제 외경·두께 근거를 넣은 보온 체적 치수 산출(한 가지 두께)로 물량을 입력하세요([주]⑨ V).')
        elif min(xs) < 91:
            blockers.append('[주]⑨ 공식은 보온두께 91㎜ 이상에만 적용합니다. 90㎜ 이하는 두께 구간 표 규칙을 쓰세요.')
        else:
            formula_x = xs.pop()
            ods = {D(str(x.get('outer_diameter_mm'))) for x in rows['rows']}
            size = str(answers.get('size_mm') or '')
            if len(ods) != 1:  # TASK-011D: C·K belong to one 구경; rows of different pipes are separate items
                blockers.append('[주]⑨의 C·K는 구경별 상수입니다. 외경이 다른 관은 구경별로 품을 나누세요.')
            elif size.isdigit() and min(ods) <= D(size):
                blockers.append(f'외경 {min(ods)}㎜가 호칭 구경 {size} 이하입니다. 호칭 구경이 아니라 실제 관 외경(예: 100A → 114.3㎜)을 근거와 함께 입력하세요.')
    resources, material_quantities = [], []
    if not questions and not blockers:
        with localcontext() as ctx:
            ctx.prec = 40  # same precision as the verified engine
            surcharge = sum((D(a['percent']) / 100 for a in triggered if a['type'] == 'labor_surcharge'), D(0))  # 1 + a1 + ... + an
            for ph in phases:
                match = [l for l in p['lines'] if l['phase'] == ph and l['select'] == chosen]
                if len(match) != 1:
                    blockers.append(f"{p['code']} 표에 해당 조합의 값이 없습니다: {chosen}")
                    resources = []
                    break
                line, q = match[0], quantities[ph]
                rate = None
                if p['calculation_type'] == 'daily_crew':
                    multiplier = D(1)
                    for a in triggered:
                        if a['type'] == 'output_multiplier':
                            multiplier *= D(a['multiplier'])
                    rate = D(line['daily_output']) * multiplier  # output correction first: it changes working days
                for m in line.get('materials', []):  # net quantities printed with the row (e.g. 13-3-1 직관의 물량), before any loss
                    material_quantities.append({**m, 'phase': ph, 'quantity': exact(q * D(m['per_quantity']))})
                for r in line['resources']:
                    factor, derivation = r['factor'], r.get('derivation', '')
                    if r.get('formula'):
                        f = r['formula']
                        factor = exact((D(f['numerator']) / formula_x ** D(f['K']) + D(f['addend'])) / D(f['C']) * D(f['multiplier']))
                        derivation = (f"[주]⑨ ({f['numerator']}/{plain(formula_x)}^{f['K']} + {f['addend']}) ÷ C {f['C']}"
                                      + (f" × {f['multiplier']}" if f['multiplier'] != '1' else '') + f" (/㎥ 보온 체적, C {r['cell']}, K {f['k_cell']})")
                    if surcharge and r['kind'] == 'labor':  # labor surcharge applies to man-days only, once
                        factor = exact(D(factor) * (1 + surcharge))
                        derivation += f' 품 할증 ×{plain(1 + surcharge)} (' + ', '.join(a['note_id'] for a in triggered if a['type'] == 'labor_surcharge') + ')'
                    item = {'name': r['name'], 'kind': r['kind'], 'unit': r['unit'], 'factor': factor, 'source_cell': r['cell'],
                            'phase': ph, 'quantity': exact(q), 'quantity_unit': p['quantity']['unit']}
                    if rate is None:
                        item.update(base_quantity=p['quantity']['base_quantity'],
                                    amount=exact(q / D(p['quantity']['base_quantity']) * D(factor)))
                    else:
                        item.update(daily_output=exact(rate), base_daily_output=line['daily_output'], output_cell=line['output_cell'],
                                    amount=exact(q / rate * D(factor)))
                        if rate != D(line['daily_output']):
                            derivation += f" 시공량 {line['daily_output']} → {exact(rate)} ({', '.join(a['note_id'] for a in triggered if a['type']=='output_multiplier')})"
                    if derivation.strip():
                        item['derivation'] = derivation.strip()
                    resources.append(item)
    if any(r['kind'] == 'equipment' for l in p['lines'] if l['phase'] in phases for r in l['resources']):
        spec_text = answers.get('equipment_spec')
        if not isinstance(spec_text, str) or spec_text.strip() in ('', '확인 필요', '미확정'):
            out['cost_questions'].append({'key': 'equipment_spec', 'label': '현장 작업조건에 맞게 선정한 장비 규격', 'kind': 'text', 'options': None})
            schema.append(out['cost_questions'][-1])
    out.update(
        status='resource_quantity_calculated' if resources else 'review_required' if blockers else 'needs_answers',
        record_id=row['rule_id'], rule_id=row['rule_id'], code=p['code'], division=p['division'].removesuffix('부문'),
        standard_title=p['title'], source_pdf_pages=p['pages'], resources=resources, material_quantities=material_quantities if resources else [],
        includes=[x['text'] for x in p['includes']],
        separate_review=[x['text'] for x in p['separate_review']] + [x['evidence'] for x in p['expenses'] if x['kind'] == 'separate_cost_decision'],
        pending_cost_rules=[{**x, 'phases': [ph for ph in x['phases'] if ph in phases], 'registered': True, 'implemented': False,
                             **({'rate': x['rate_by']['rates'].get(chosen.get(x['rate_by']['key'])),
                                 'rate_cell': x['rate_by']['cells'].get(chosen.get(x['rate_by']['key']))} if x.get('rate_by') else {})}
                            for x in p['expenses'] if set(x['phases']) & set(phases)],
        rule_provenance=[f"{row['rule_id']} | 개정 {row['revision']} | 검토자 {row['reviewer']} | 검토 {row['reviewed_at']}",
                         '근거 ID: ' + ', '.join(sorted(r['cell'] for l in p['lines'] if l['select'] == chosen and l['phase'] in phases for r in l['resources'])
                                                 + [x['note_id'] for x in p['expenses']])
                         + (f" | 기준 설치 규칙 {p['base_rule']['rule_id']}" if p['base_rule'] else '')]
                        + (['13-4-6(PDF 825쪽) → 유지관리 4-1-7(PDF 979~980쪽) 준용'] if (p['base_rule'] or {}).get('reference_pdf_page') else []))
    out['work_scope_review'] = work_scope_review(p, chosen, answers, conditions, phases)
    if plant_valve and resources:
        size = plain(_number(answers['size_mm']))
        source_size = '25 mm 이하' if chosen['size_mm'] == '25이하' else f"{chosen['size_mm']} mm"
        out['valve_spec'] = f"{chosen['valve_type']} · 실제 {size} mm · 원문 행 {source_size} · {chosen['pressure']}"
    return out


def work_scope_review(payload, chosen, answers, conditions, phases):
    """Report the reviewed notes from the revision that supplied the calculation."""
    code = payload['code']
    known_source = payload['document_hash'] == PDF_HASH
    evidence = payload['evidence']
    decisions = {}
    for condition in conditions:
        value = answers.get(condition['key'])
        if isinstance(value, str) and value:
            for note_id in condition.get('evidence_ids', []):
                decisions.setdefault(note_id, []).append(f"{condition['label']} → {value}")

    display = {}

    def add(kind, note_id, text=None, selection=None):
        note = evidence.get(note_id)
        if note and note.get('kind') == 'note':
            display[kind, note_id] = {
                'kind':kind, 'text':text or note['text'],
                'selection':selection or ' · '.join(dict.fromkeys(decisions.get(note_id, []))),
                'page':note['pdf_page'], 'source':note_id,
            }

    for note in payload['includes']:
        note_id, detail = note['note_id'], note['text']
        if known_source and code == '2-7-1' and '보호망' in detail:
            val = answers.get('site_net')
            body = '쌍줄비계 본체(발판·이동용 내부계단) 설치·해체'
            if val == '보호망 포함':
                body += '와 비계주위 보호망 설치·해체 · 같은 범위의 보호망은 별도 계상하지 않습니다.'
            add('기본품 포함', note_id, body, val if val in ('보호망 포함','보호망 없음') else '보호망 시공 미확정')
            if val == '보호망 없음':
                change = next((x for x in payload['adjustments'] if x['key'] == 'site_net'), None)
                if change:
                    add('제외 작업', change['note_id'], f"비계주위 보호망 시공 범위 제외 · 일당 시공량 × {change['multiplier']}", val)
        elif known_source and code == '13-1-3' and 'Flange' in detail:
            val = chosen.get('valve_type')
            if val == 'Flange Type':
                add('기본품 포함', note_id, selection=val)
            elif val:
                add('제외 작업', note_id, selection=f'{val} 선택 · Flange 조건에 해당하지 않음')
        elif known_source and code == '13-3-1' and '절단 가공' in detail:
            if payload['rule_key'].endswith(':parts'):
                part = chosen.get('part')
                add('원문 범위 참고' if part == 'Hanger(개당)' else '기본품 범위', note_id, selection=part)
        else:
            add('기본품 포함', note_id)
    for note in payload['separate_review']:
        text = compact(note['text'])
        cross_reference = (known_source and code == '11-2-2' and '바탕만들기는' in text and '준하여계상' in text
                           or code in ('2-7-1','2-7-4') and '2-7-9' in text)
        kind = '별도 산정' if cross_reference or re.search(r'별도(계상|산정|계산)', text) else '별도 검토'
        add(kind, note['note_id'])
    for note_id, disposition in payload.get('dispositions', {}).items():
        note = evidence.get(note_id, {})
        source_text = compact(note.get('text', ''))
        if disposition == 'applicability' and '제외' in source_text:
            add('적용 범위·제외', note_id)
        if disposition == 'applicability' and re.search(r'별도(계상|산정|계산)', source_text):
            add('별도 산정', note_id)
    if known_source and code == '9-1-2' and (method := chosen.get('install_type')):
        for note_id, intent in payload['info_reasons'].items():
            if intent.startswith('설치 유형') and compact(evidence[note_id]['text'].lstrip('②③④ ')).startswith(compact(method)+'는'):
                add('기본품 범위', note_id, selection=method)
    for expense in payload['expenses']:
        if expense['kind'] == 'separate_cost_decision' and set(expense['phases']) & set(phases):
            add('별도 산정', expense['note_id'])
    return list(display.values())


def by_id(con, rule_id):
    """One stored revision (integrity-checked), whether or not it is still the latest."""
    row = con.execute('SELECT * FROM standard_rules WHERE rule_id=?', (rule_id,)).fetchone() if has_table(con) else None
    if row is None:
        return None
    row = dict(row)
    payload = json.loads(row['payload_json'])
    require(sha(payload) == row['payload_sha256'] and payload['document_hash'] == row['document_hash'], '등록 규칙의 무결성 확인에 실패했습니다.')
    return row, payload


def diff_rules(old, new):
    """Human-readable differences between two payloads of one rule key."""
    out = []
    if old['title'] != new['title']:
        out.append(f"품셈 제목: {old['title']} → {new['title']}")
    if old['quantity'] != new['quantity']:
        out.append(f"공량 기준: {old['quantity']} → {new['quantity']}")

    def table(p):
        return {(line['phase'], tuple(sorted(line['select'].items()))):
                (line.get('daily_output'), {r['name']: r['factor'] for r in line['resources']}) for line in p['lines']}
    a, b = table(old), table(new)
    for key in sorted(set(a) | set(b), key=str):
        label = f"{PHASE_NAMES.get(key[0], key[0])} {', '.join(v for _, v in key[1]) or '(단일 행)'}"
        if key not in a:
            out.append(f'추가된 표 항목: {label}')
        elif key not in b:
            out.append(f'삭제된 표 항목: {label}')
        elif a[key] != b[key]:
            out.append(f'계수 변경: {label} {a[key]} → {b[key]}')
    for part, name, shown in (('selectors', '선택 항목', lambda x: f"{x['label']} {x['values']}"),
                              ('conditions', '적용 조건', lambda x: f"{x['label']} (필요 답: {x['required']})"),
                              ('adjustments', '보정', lambda x: f"{x['label']} {x.get('multiplier') or x.get('percent')}"),
                              ('expenses', '직접경비 규정', lambda x: f"{x['kind']} {x.get('rate', '')} {x['evidence']}"),
                              ('includes', '포함 작업', lambda x: x['text']), ('separate_review', '별도 계상', lambda x: x['text'])):
        before, after = [shown(x) for x in old[part]], [shown(x) for x in new[part]]
        out += [f'{name} 삭제·변경 전: {x}' for x in before if x not in after]
        out += [f'{name} 추가·변경 후: {x}' for x in after if x not in before]
    if (old['base_rule'] or {}).get('rule_id') != (new['base_rule'] or {}).get('rule_id'):
        out.append(f"기준 설치 규칙: {(old['base_rule'] or {}).get('rule_id')} → {(new['base_rule'] or {}).get('rule_id')}")
    return out or ['계산에 쓰는 값·조건의 차이는 없습니다(근거 식별 정보 또는 검토 정보만 다름).']


# ---------------------------------------------------------------- command line

def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--pdf', type=Path, required=True)
    sub = parser.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('evidence'); a.add_argument('page', type=int); a.add_argument('code')
    a = sub.add_parser('verify'); a.add_argument('spec', type=Path); a.add_argument('--out', type=Path)
    a = sub.add_parser('approve'); a.add_argument('spec', type=Path); a.add_argument('--reviewer', required=True)
    a.add_argument('--checked', type=Path, required=True, help='JSON list of evidence IDs the reviewer checked against the PDF')
    a.add_argument('--confirm-sha256', required=True); a.add_argument('--ai-draft', type=int); a.add_argument('--note', default='')
    sub.add_parser('list')
    a = sub.add_parser('review-ai-draft'); a.add_argument('draft_id', type=int); a.add_argument('--reviewer', required=True)
    a.add_argument('--decision', choices=('approved', 'rejected', 'needs_changes'), required=True); a.add_argument('--checked', type=Path)
    args = parser.parse_args()
    backup = migrate(args.db)
    if backup:
        print('기존 DB를 백업했습니다:', backup.name)
    index = args.db.with_name(args.db.stem + '_search.sqlite')
    with closing(base_connect(args.db)) as con:
        seed(args.pdf, con, index)
        if args.cmd == 'evidence':
            with open_registered(args.pdf) as doc, closing(sqlite3.connect(index)) as idx:
                sec, ev = build_section(doc, idx, PDF_HASH, args.page, args.code)
            print(sec['title'], [(t['table_no'], t['status'], t['basis']) for t in sec['tables']])
            for e in ev:
                print(e['evidence_id'], e['text'] if e['kind'] == 'note' else f"{e['row_path']} {e['col_path']} = {e['value']} {e['unit']}")
        elif args.cmd == 'verify':
            payload, digest_sha = preview(con, args.pdf, index, _load(args.spec))
            print(payload['rule_key'], payload['title'], '| PDF', payload['pages'], '쪽')
            for i, e in payload['evidence'].items():
                print(' ', i, f"p{e['pdf_page']}", e['text'] if e['kind'] == 'note' else f"{e['row_path']} {e['col_path']} = {e['value']} {e['unit']}")
            print('주석 처리:', json.dumps(payload['dispositions'], ensure_ascii=False))
            print('sha256', digest_sha)
            if args.out:
                with args.out.open('x', encoding='utf-8') as f:
                    json.dump({'sha256': digest_sha, 'evidence_ids': sorted(payload['evidence']), 'payload': payload}, f, ensure_ascii=False, indent=1)
        elif args.cmd == 'approve':
            checked = _load(args.checked)
            require(isinstance(checked, list), '--checked 파일은 근거 ID 목록이어야 합니다.')
            print(approve(con, args.pdf, index, _load(args.spec), args.reviewer, checked, args.confirm_sha256, args.ai_draft, args.note))
        elif args.cmd == 'list':
            print(json.dumps(list_rules(con, PDF_HASH), ensure_ascii=False, indent=1))
        else:
            from ai_assist.exaone import ExaoneProvider
            from ai_assist.runner import AIAssistant
            ai = AIAssistant(args.db, index, args.pdf, ExaoneProvider(key_source=lambda: ''))  # review never transmits
            print(json.dumps(ai.review(args.draft_id, args.reviewer, args.decision, _load(args.checked) if args.checked else []), ensure_ascii=False))


if __name__ == '__main__':
    main()
