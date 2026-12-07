"""Read the registered pipe crew tables whose two vertical lists share a printed block."""
import re
from decimal import Decimal

from ai_assist.evidence import _lines, compact
from ai_assist.rules import label_range

PROFILES = {
    '1-1-2': (701, (1, 2, 3), 4, 9, '탄소강관 아크용접 옥내 일반배관 (기계실·화장실·옥외 암거 제외)'),
    '1-5-1': (711, (1,), 2, 6, '일반 경질 PVC 옥내 일반배관, 접착제 접합'),
    '1-5-2': (711, (1,), 2, 6, '일반 경질 PVC 옥내 일반배관, 고무링 캡조임'),
    '1-5-3': (712, (1,), 2, 6, '고강도 경질 PVC 옥내 일반배관, 고무링 캡조임'),
    '3-1-1': (721, (1,), 2, None, '고무발포·발포폴리에틸렌 보온재의 기계설비배관 일반마감(PVC보온테이프·알루미늄 밴드)'),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def manual_rate(text):
    rates = re.findall(r'(\d+(?:\.\d+)?)\s*%', text)
    require(len(rates) == 2 and ('인력시공' in text or '본 품의' in text) and '고소작업대' in text and '계상' in text,
            '인력시공·고소작업대의 공식 경비 비율을 구분하지 못했습니다.')
    return Decimal(rates[0])


PLANT_VALVE_TYPES = {1: 'Screwed Type', 2: 'Welder-Back Screwed Type', 3: 'Flange Type'}
PLANT_VALVE_ROLES = ('플랜트 배관공', '특별 인부')


def plant_valve_cells(doc, tables, cells):
    """13-1-3 PDF 790-791: one table per connection type, read from its printed title.

    The role columns print no unit. Chapter 13 marks only non-labor units separately (crane '(시간)' in
    13-1-7), the basis '(개당)' is printed and common 1-1-3 sets 품 = 8-hour day, so a role value is 인 per valve.
    Size labels lose only 'ø' and spaces ('ø 25이하' = 'ø25이하') so the three tables share one size list.
    """
    require([t['table_no'] for t in tables] == [1, 2, 3] and all(t['status'] == 'complete' and t['basis'] == '개당' for t in tables),
            '13-1-3의 연결 형식별 세 표를 개당 기준의 완전한 표로 확인하지 못했습니다.')
    out = []
    for t in tables:
        name = PLANT_VALVE_TYPES[t['table_no']]
        x0, y0, x1, _ = t['bbox']
        above = doc[t['pdf_page'] - 1].get_text('text', clip=(x0, y0 - 45, x1, y0))
        require(compact(f"{t['table_no']}. {name}") in compact(above), f'표 {t["table_no"]}의 원문 제목이 {name}이 아닙니다.')
        own = [c for c in cells if c['table_no'] == t['table_no']]
        require(own, f'표 {t["table_no"]}에 값이 없습니다.')
        for c in own:
            col = c['col_path'] or []
            require(c['unit'] is None and len(col) == 3 and compact(col[0]) == compact('사용압력 (VALVE)') and col[1].endswith('㎏/㎠')
                    and col[2] in PLANT_VALVE_ROLES and c['row_path'] and re.fullmatch(r'\d+\.\d{3}', c['value'] or ''),
                    f'{c["evidence_id"]}의 압력·직종 머리글 또는 값 형식이 예상과 다릅니다.')
            out.append({**c, 'unit': '인', 'calculation_status': 'ready', 'unit_source': 'verified_plant_valve_layout',
                        'row_path': [re.sub(r'[ø\s]', '', c['row_path'][-1])], 'col_path': [name, col[1], col[2]]})
    return out


PLANT_PUMP_TYPES = {1: '원심펌프(2단)', 3: 'Rotary Pump, Centrifugal pump(3,4 stage)'}
PLANT_PUMP_ROLES = ('목공', '플랜트기계설치공', '인력운반공', '특별인부')


def plant_pump_cells(doc, tables, cells):
    """13-5-12 PDF 841-842, tables 1 and 3 (the same four roles). Each printed row total '계' must equal the sum of
    its roles, or the rule is not registered. Role values print no unit and are read as 인 per 대, as in 13-1-3.
    Table 2 (대용량) has other roles and two rows whose printed totals differ from their sums; it is held."""
    require([t['table_no'] for t in tables] == [1, 3] and all(t['status'] == 'complete' and t['basis'] == '대당' for t in tables),
            '13-5-12의 1·3번 표를 대당 기준의 완전한 표로 확인하지 못했습니다.')
    out = []
    for t in tables:
        name = PLANT_PUMP_TYPES[t['table_no']]
        x0, y0, x1, _ = t['bbox']
        above = doc[t['pdf_page'] - 1].get_text('text', clip=(x0, y0 - 45, x1, y0))
        require(compact(f"{t['table_no']}. {name}") in compact(above), f'표 {t["table_no"]}의 원문 제목이 {name}이 아닙니다.')
        rows = {}
        for c in cells:
            if c['table_no'] == t['table_no']:
                require(c['row_path'] and len(c['col_path'] or []) == 1 and re.fullmatch(r'\d+\.\d+', c['value'] or ''),
                        f'{c["evidence_id"]}의 행·열 또는 값 형식이 예상과 다릅니다.')
                rows.setdefault(c['row_path'][-1], {})[compact(c['col_path'][0])] = c
        require(rows, f'표 {t["table_no"]}에 값이 없습니다.')
        for label, by_role in rows.items():
            require(set(by_role) == set(PLANT_PUMP_ROLES) | {'계'}, f'{label} 행의 직종 열이 원문 머리글과 다릅니다.')
            require(sum(Decimal(by_role[r]['value']) for r in PLANT_PUMP_ROLES) == Decimal(by_role['계']['value']),
                    f'{name} {label} 행의 직종 합이 원문 계와 다릅니다. 계산 보류.')
            out += [{**by_role[r], 'unit': '인', 'calculation_status': 'ready', 'unit_source': 'verified_plant_pump_layout',
                     'row_path': [re.sub(r'[,\s]', '', label)], 'col_path': [name, r]} for r in PLANT_PUMP_ROLES]
    return out


INSULATION_MATERIALS = ('고무발포보온재', '발포폴리에틸렌보온재')  # [주]① names only these two; the glass-wool column is held
INSULATION_BANDS = {'25㎜이하': ['0', '25'], '50㎜이하': ['25', '50']}


def read_insulation_crew(doc, table, code):
    """3-1-1 PDF 721: one crew (보온공 2, 보통인부 1) for every size; daily output per size, material and thickness band."""
    page = doc[table['pdf_page'] - 1]
    matches = [t for t in page.find_tables() if all(abs(a - b) < 0.2 for a, b in zip(t.bbox, table['bbox']))]
    require(len(matches) == 1 and table['basis'] == '일당', '원문의 일당 작업조 표를 하나로 찾지 못했습니다.')
    grid = matches[0]
    head = [[compact(x) for x in row] for row in grid.extract()[:3]]
    want = [compact(x) for x in ('구분', '단위', '수량', '배관규격(mm)', '시공량(m)', *INSULATION_MATERIALS, '유리면보온재(글라스울)',
                                 '보온두께25㎜이하', '보온두께50㎜이하')]
    require(grid.col_count == 10 and head[0][:5] == want[:5] and [head[1][c] for c in (4, 6, 8)] == want[5:8]
            and head[2][4:10] == want[8:] * 3, '보온 표의 재질·두께 머리글이 원문과 다릅니다.')
    rects = grid.rows[3].cells
    group, units, counts, labels = [_lines(page, r) for r in rects[:4]]
    require([compact(x[1]) for x in group] == ['보온공', '보통인부'] and [x[1] for x in units] == ['인', '인']
            and all(abs(a[0] - b[0]) <= 3 and abs(a[0] - c[0]) <= 3 for a, b, c in zip(group, units, counts)),
            '보온 작업조의 직종·단위·수량 행이 대응하지 않습니다.')
    evidence, crew = [], []

    def cell(key, row, col, unit, text):
        require(re.fullmatch(r'\d+(?:\.\d+)?', text[1]) and Decimal(text[1]) > 0, '작업조 또는 시공량의 원문 수치가 모호합니다.')
        evidence.append({'kind': 'cell', 'evidence_id': key, 'pdf_page': table['pdf_page'], 'value': text[1],
                         'unit': unit, 'row_path': row, 'col_path': col, 'bbox': text[2]})
        return text[1]
    for i, (name, count) in enumerate(zip(('보온공', '보통인부'), counts), 1):
        key = f'{code}:t1:crew1:r{i}:c3'
        crew.append({'name': name, 'kind': 'labor', 'unit': '인·일', 'cell': key, 'factor': cell(key, [name], ['일일 수량'], '인', count)})
    lines, sizes = [], []
    columns = {(INSULATION_MATERIALS[m], band): 4 + 2 * m + b for m in (0, 1) for b, band in enumerate(INSULATION_BANDS)}
    outputs = {col: _lines(page, rects[col]) for col in columns.values()}
    for i, label in enumerate(labels):
        bounds = label_range(label[1])
        require(bounds and bounds[0] == bounds[1] and bounds[0] not in sizes, '원문 구경의 순서를 확인할 수 없거나 같은 구경이 중복됩니다.')
        sizes.append(bounds[0])
        for (material, band), col in columns.items():
            out = outputs[col]
            require(len(out) == len(labels) and abs(out[i][0] - label[0]) <= 3, '구경과 시공량의 행이 서로 대응하지 않습니다.')
            key = f'{code}:t1:r{i + 1}:c{col + 1}'
            lines.append({'phase': 'install', 'select': {'size_mm': label[1], 'insulation_material': material, 'thickness_mm': band},
                          'resources': crew, 'output_cell': key,
                          'daily_output': cell(key, [label[1]], ['시공량(m)', material, f'보온두께 {band}'], 'm', out[i])})
    require(lines and sizes == sorted(sizes), '시공량 표가 비었거나 구경 순서가 불명확합니다.')
    selectors = [{'key': 'size_mm', 'label': '원문 배관규격(mm)', 'kind': 'size', 'values': [x[1] for x in labels]},
                 {'key': 'insulation_material', 'label': '보온재 ([주]① 두 재질만, 유리면은 보류)', 'kind': 'choice', 'values': list(INSULATION_MATERIALS)},
                 {'key': 'thickness_mm', 'label': '보온 두께(mm)', 'kind': 'upto', 'values': list(INSULATION_BANDS), 'bounds': INSULATION_BANDS}]
    return lines, selectors, evidence


def valve_cells(doc, table, keep_dash=False):
    pno = table['pdf_page']
    page = doc[pno-1]
    matches = [t for t in page.find_tables() if all(abs(a - b) < 0.2 for a, b in zip(t.bbox, table['bbox']))]
    require(len(matches) == 1, '일반 밸브 표가 하나로 식별되지 않습니다.')
    grid = matches[0]
    headers = grid.extract()
    require(grid.row_count == 3 and grid.col_count == 6 and [compact(headers[1][i]) for i in (1, 2, 4, 5)] ==
            ['배관공(인)', '보통인부(인)'] * 2, '일반 밸브 표의 좌우 머리글을 확인하세요.')
    evidence = []
    for start in (0, 3):
        labels, plumbers, workers = [_lines(page, cell) for cell in grid.rows[2].cells[start:start + 3]]
        require(len(labels) == len(plumbers) == len(workers), '일반 밸브 구경과 직종 열의 행 개수가 다릅니다.')
        for i, (label, pl, wk) in enumerate(zip(labels, plumbers, workers), 1):
            require(abs(label[0] - pl[0]) <= 3 and abs(label[0] - wk[0]) <= 3, '일반 밸브 구경과 작업량의 행이 대응하지 않습니다.')
            for col, text, role in [(start + 2, pl, '배관공'), (start + 3, wk, '보통인부')]:
                if re.fullmatch(r'[-–—−]', text[1]):
                    if keep_dash:  # TASK-010G: the printed dash stays a dash; no 0 is created from it
                        evidence.append({'kind': 'cell', 'evidence_id': f'5-1-1:t1:r{i}:c{col}', 'pdf_page': pno, 'value': text[1],
                                         'unit': None, 'row_path': [label[1]], 'col_path': ['수량', role], 'bbox': text[2], 'dash': True})
                    continue
                require(re.fullmatch(r'\d+\.\d+', text[1]) and Decimal(text[1]) > 0, '일반 밸브 작업량 값이 모호합니다.')
                evidence.append({'kind': 'cell', 'evidence_id': f'5-1-1:t1:r{i}:c{col}', 'pdf_page': pno,
                                 'value': text[1], 'unit': '인', 'row_path': [label[1]],
                                 'col_path': ['수량', role], 'bbox': text[2]})
    return evidence


def read_crew(doc, table, code):
    page = doc[table['pdf_page'] - 1]
    matches = [t for t in page.find_tables() if all(abs(a - b) < 0.2 for a, b in zip(t.bbox, table['bbox']))]
    require(len(matches) == 1 and table['basis'] == '일당', '원문의 일당 작업조 표를 하나로 찾지 못했습니다.')
    grid = matches[0]
    require([compact(x) for x in grid.extract()[0]] == ['구분', '단위', '수량', '관규격(mm)', '시공량(m)'], '일당 작업조 표의 열 머리글이 다릅니다.')
    roles = ('배관공', '보통인부')
    evidence, lines, sizes = [], [], []

    def aligned(left, right):
        return len(left) == len(right) and all(abs(a[0] - b[0]) <= 3 for a, b in zip(left, right))

    def cell(key, row, col, unit, text):
        require(re.fullmatch(r'\d+(?:\.\d+)?', text[1]) and Decimal(text[1]) > 0, '작업조 또는 시공량의 원문 수치가 모호합니다.')
        evidence.append({'kind': 'cell', 'evidence_id': key, 'pdf_page': table['pdf_page'], 'value': text[1],
                         'unit': unit, 'row_path': row, 'col_path': [col], 'bbox': text[2]})
        return text[1]

    for block, row in enumerate(grid.rows[1:], 1):
        rects = row.cells
        group = _lines(page, rects[0]) if rects[0] else []
        if [compact(x[1]) for x in group] == ['비고']:
            continue
        require(len(rects) == 5 and all(rects), '병합 셀이 작업조 표의 예상 형식과 다릅니다.')
        units, counts, labels, outputs = [_lines(page, r) for r in rects[1:]]
        require(tuple(compact(x[1]) for x in group) == roles and [x[1] for x in units] == ['인', '인']
                and aligned(group, units) and aligned(group, counts) and labels and aligned(labels, outputs),
                '작업조·단위 또는 구경·시공량의 행이 서로 대응하지 않습니다.')
        crew = []
        for i, (name, count) in enumerate(zip(roles, counts), 1):
            key = f'{code}:t1:crew{block}:r{i}:c3'
            crew.append({'name': name, 'kind': 'labor', 'unit': '인·일', 'cell': key,
                         'factor': cell(key, [name], '일일 수량', '인', count)})
        for i, (label, output) in enumerate(zip(labels, outputs), 1):
            size = label[1]
            bounds = label_range(size)
            require(bounds and bounds[0] == bounds[1] and bounds[0] > 0 and bounds[0] not in sizes,
                    '원문 구경의 순서를 확인할 수 없거나 같은 구경이 중복됩니다.')
            sizes.append(bounds[0])
            key = f'{code}:t1:crew{block}:r{i}:c5'
            lines.append({'phase': 'install', 'select': {'size_mm': size}, 'resources': crew,
                          'output_cell': key, 'daily_output': cell(key, [size], '시공량', 'm', output)})
    require(lines and sizes == sorted(sizes), '시공량 표가 비었거나 구경 순서가 불명확합니다.')
    return lines, [{'key': 'size_mm', 'label': '원문 관규격(mm)', 'kind': 'size',
                    'values': [line['select']['size_mm'] for line in lines]}], evidence
