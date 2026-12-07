"""Verify scalar changes in supported common-policy table cells against the 2026 layout."""
from decimal import Decimal as D
import re

import fitz

MATERIAL_CELLS = {
    (77,1,1,1): {3:'ordinary_bolt', 4:'high_strength_bolt', 5:'steel_plate', 6:'steel_pipe', 13:'stainless_plate'},
    (77,2,1,1): {0:'stainless_pipe'},
    (78,0,1,1): {6:'pvc_pe_pipe', 9:'paint', 34:'insulation'},
}
MATERIAL_LABELS = {'ordinary_bolt':'일반볼트', 'high_strength_bolt':'고장력볼트( H . T . B )',
                   'steel_plate':'강판( 板 )', 'steel_pipe':'강관', 'stainless_plate':'스테인리스강판',
                   'stainless_pipe':'스테인리스강관', 'pvc_pe_pipe':'PVC관/PE관', 'paint':'도료', 'insulation':'단열재'}


def material_rates(before, after, positions):
    from source_registry import require
    pattern = r"\d+(?:\.\d+)?(?:∼\d+(?:\.\d+)?)?(?:\('[^)]{1,30}\))?"
    a, b = (re.findall(pattern, row) for row in (before, after))
    require(' '.join(a)==before and ' '.join(b)==after and len(a)==len(b), '재료할증 병합 칸의 값 대응을 확인할 수 없습니다.')
    result = {}
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        m, n = (re.fullmatch(r"(\d+(?:\.\d+)?)(\('[^)]{1,30}\))?", v) for v in (x,y))
        require(i in positions and m and n and m[2]==n[2] and D(n[1])<=100, '지원되는 재료의 같은 조건·단위·주석 요율만 변경할 수 있습니다.')
        result[positions[i]] = ([m[1]], [n[1]], '%', i)
    return result


def verify_material_row(page, cells, slot, expected, value):
    from source_registry import require
    require(cells[0] and cells[1], '병합 표의 라벨과 요율 칸이 필요합니다.')
    labels, rates = (page.get_text('words', clip=fitz.Rect(cell)) for cell in cells[:2])
    # A supported price row begins with a numeral. Footnote continuation words do not create price rows.
    rows = sorted((w for w in rates if re.match(r'\d',w[4])), key=lambda w:(w[1]+w[3])/2)
    require(len(rows)>slot and re.match(r'\d+(?:\.\d+)?',rows[slot][4])[0]==value, '병합 표의 요율 행 순서가 맞지 않습니다.')
    y = (rows[slot][1]+rows[slot][3])/2
    label = ''.join(w[4] for w in sorted(labels,key=lambda w:w[0]) if abs((w[1]+w[3])/2-y)<5)
    require(label==''.join(expected.split()), '재료 이름과 백분율이 같은 인쇄 행에 있지 않습니다.')


def boundaries(key, text):
    from source_registry import require
    if key == 'time_bounds':
        m = re.fullmatch(r'(\d+(?:\.\d+)?)시간 이하(?: (\d+(?:\.\d+)?)시간 〃){4}',text)
        values = re.findall(r'(\d+(?:\.\d+)?)시간',text)
        last = D(6)
        require(m, '작업시간 경계의 이하 조건과 기존 다섯 구간을 유지해야 합니다.')
    else:
        num = r'\d+(?:\.\d+)?'
        m = re.fullmatch(fr'- ({num})m 미만((?: - {num}m 이상 ~ {num}m 미만){{5}}) - 60m 초과',text)
        require(m, '고소작업은 미만·이상 경계와 기존 여섯 구간을 유지해야 합니다.')
        values = [m[1]]
        for lo, hi in re.findall(fr'({num})m 이상 ~ ({num})m 미만',m[2]):
            require(D(lo)==D(values[-1]), '고소작업 구간이 겹치거나 비어 있습니다.')
            values.append(hi)
        last = D(60)
    edges = list(map(D, values))
    require(edges[-1]==last and all(a<b for a,b in zip([D(0)]+edges,edges)), '구간을 순서대로 입력하고 기존 최외곽 경계를 유지해야 합니다.')
    return values


def policy_values(old,new,page_map,kind,sections):
    from source_registry import require, compare_docs, _grids
    # Page, table (zero based), row, column. Each supported slot retains its 2026 semantics.
    slots={(84,0,1,2):'scaffold',(84,0,2,2):'lift',(85,1,1,2):'time',
           (84,0,1,1):'scaffold_bounds',(84,0,2,1):'lift_bounds',(85,1,1,1):'time_bounds',
           (80,0,1,2):'security',(86,0,1,2):'special',(86,1,1,2):'environment'} if kind=='general' else MATERIAL_CELLS
    changes=[]; values={}; masks=[]
    for old_page,new_page in page_map.items():
        p=int(old_page)
        a,b=_grids(old,p),_grids(new,new_page)
        if kind=='material':
            for (page,ti,ri,ci), categories in MATERIAL_CELLS.items():
                if page!=p:
                    continue
                for doc,number,grids in ((old,p,a),(new,new_page,b)):
                    require(ti<len(grids) and ri<len(grids[ti]) and ci<len(grids[ti][ri]), '재료할증 표 구조가 달라졌습니다.')
                    table=doc[number-1].find_tables().tables[ti]
                    entries=(table.extract()[ri][ci] or '').splitlines()
                    for slot,name in categories.items():
                        value=re.match(r'\d+(?:\.\d+)?',entries[slot]) if slot<len(entries) else None
                        require(value,'병합 표의 재료 요율이 없습니다.')
                        verify_material_row(doc[number-1],table.rows[ri].cells,slot,MATERIAL_LABELS[name],value[0])
        if a==b:continue
        require(len(a)==len(b),'공통 정책 표 개수가 달라졌습니다.')
        for ti,(left,right) in enumerate(zip(a,b)):
            require([len(r) for r in left]==[len(r) for r in right],'공통 정책 표 행·열 구조가 달라졌습니다.')
            for ri,(row_a,row_b) in enumerate(zip(left,right)):
                for ci,(x,y) in enumerate(zip(row_a,row_b)):
                    if x==y:continue
                    key=slots.get((p,ti,ri,ci))
                    require(key,'검증된 요율 칸 밖의 표 내용 또는 적용 조건이 바뀌었습니다.')
                    if kind=='material':
                        changed=material_rates(x,y,key)
                    elif key.endswith('_bounds'):
                        changed={key:(boundaries(key,x),boundaries(key,y),'시간' if key=='time_bounds' else 'm',None)}
                    else:
                        changed={key:(*read_value(key,x,y),'%',None)}
                    ta=old[p-1].find_tables().tables[ti];tb=new[new_page-1].find_tables().tables[ti]
                    rect_a,rect_b=ta.rows[ri].cells[ci],tb.rows[ri].cells[ci]
                    require(rect_a and rect_b,'요율 칸 위치가 없습니다.')
                    if kind=='general' and key.endswith('_bounds'):
                        require(len(ta.extract()[ri][ci].splitlines())==len(tb.extract()[ri][ci].splitlines()),
                                '구간과 할증률의 인쇄 행 대응이 변경됐습니다.')
                    masks.append(((p,rect_a),(new_page,rect_b)))
                    for name,(before,after,unit,slot) in changed.items():
                        values[name]=after
                        changes.append({'key':name,'old':before,'new':after,'pdf_page':new_page,'table':ti+1,
                                        'row':ri+1,'column':ci+1,'unit':unit,'cell':list(rect_b),
                                        **({'merged_row':slot+1,'label':MATERIAL_LABELS[name]} if slot is not None else {})})
    require(changes,'승인할 수 있는 요율 변경을 원문에서 확인하지 못했습니다.')
    # The table proof alone misses rewritten prose and footnotes. Compare the actual sections after hiding only reviewed cells.
    with fitz.open(stream=old.tobytes(),filetype='pdf') as old_masked,fitz.open(stream=new.tobytes(),filetype='pdf') as new_masked:
        touched=[set(),set()]
        for pair in masks:
            for i,(doc,(page,box)) in enumerate(zip((old_masked,new_masked),pair)):
                doc[page-1].add_redact_annot(fitz.Rect(*box),fill=False)
                touched[i].add(page)
        for doc,pages in zip((old_masked,new_masked),touched):
            for page in pages:doc[page-1].apply_redactions(images=0,graphics=0)
        required={r['code'] for r in sections}
        compare=[r for r in compare_docs(old_masked,new_masked) if r['code'] in required and (r['division'] or '').startswith('공통')]
        require({r['code'] for r in compare}==required and all(r['status'] in ('same','moved') for r in compare),
                '요율 이외의 구역 본문, 적용 조건 또는 주석이 달라져 기존 계산 방식을 사용할 수 없습니다.')
    return values,changes


def read_value(key,before,after):
    from source_registry import require
    if key in ('scaffold','lift'):
        pattern=r'- ((?:\d+(?:\.\d+)?% ){5})(10m마다 \d+%씩 가산)'
        a,b=re.fullmatch(pattern,before),re.fullmatch(pattern,after)
        require(a and b and a[2]==b[2],'고소작업의 60m 미만 구간 요율만 변경할 수 있습니다.')
        before=['0']+a[1].strip().replace('%','').split()
        after=['0']+b[1].strip().replace('%','').split()
    elif key=='time':
        require(all(re.fullmatch(r'(?:\d+(?:\.\d+)?% ){4}\d+(?:\.\d+)?%',s) for s in (before,after)),
                '작업시간 제한의 같은 5구간 요율만 검증할 수 있습니다.')
        before,after=(s.replace('%','').split() for s in (before,after))
    elif key=='special':
        pattern=r'(\d+(?:\.\d+)?)\s*~\s*(\d+(?:\.\d+)?)%'
        a,b=re.fullmatch(pattern,before),re.fullmatch(pattern,after)
        require(a and b and D(b[1])<=D(b[2]),'특수작업 요율은 범위를 유지해야 합니다.')
        before,after=list(a.groups()),list(b.groups())
    else:
        pattern=r'(\d+(?:\.\d+)?)%' + (r' (50%) (50%) (50%)' if key=='security' else '')
        a,b=re.fullmatch(pattern,before),re.fullmatch(pattern,after)
        require(a and b,'기존 단일 요율 구조가 바뀌었습니다.')
        before,after=[a[1]],[b[1]]
    require(all(D(0)<=D(x)<=100 for x in after),'백분율 원문 범위가 틀렸습니다.')
    return before,after
