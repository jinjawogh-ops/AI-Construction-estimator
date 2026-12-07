"""Local candidate retrieval over the registered page text and heading index."""
from contextlib import closing
from bisect import bisect_right
from collections import Counter, defaultdict
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import re
import sqlite3

from pdf_source import norm
from db_engine import PDF_HASH
from work_intent import FACILITY, classify, is_facility, removal_candidate


ALIASES = {
    'pvc': ('피브이씨', '폴리염화비닐관', '염화비닐관'),
    '익스팬션조인트': ('익스펜션조인트', '신축이음', '팽창이음'),
    '플랜지': ('flange', '플랜지', '후렌지'),
    '피팅': ('fitting', '피팅', '핏팅'),
    '밸브': ('valve', '밸브', '밸브류'),
    '일반밸브': ('매뉴얼밸브', '수동밸브', 'manualvalve'),
    '배관보온': ('배관보온재', '파이프보온', '배관단열'),
    '해체': ('철거', '탈거'), '설치': ('신설', '설치'),
    '비계': ('아시바',),
    '펌프': ('pump', '펌프'), '양중장비': ('양중기', '양중장비'),
}
OBJECTS = ('시스템비계','배관보온','익스팬션조인트','밸브','플랜지','피팅','펌프')
MATERIALS = ('pvc','강관','동관','스테인리스')
# Pilot rules and the ui_controller.route family that actually applies them.
REGISTERED = {(103,'2-7-2'):'scaffold',(104,'2-7-3'):'scaffold',(978,'4-1-4'):'insulation'}
METHODS = ('인력','양중장비','접착제','고무링','나사식','용접','그루브','일반마감','칼라함석','고강도','수중','집수정')
WORK_TARGETS = {
    'metal': ('잡철물·철재 지지물', ('잡철물','지지대','지지물','행거','앵글','브라켓',
                                      '규격철물','철재난간','점검용계단난간',*FACILITY)),
    'valve': ('밸브', ('밸브','액추에이터')),
    'pipe': ('배관', ('배관','배수관','수도관','관부설','관접합')),
    'insulation': ('보온·단열', ('보온','단열')),
    'coating': ('도장·바탕처리', ('도장','도료','페인트','바탕만들기','바탕처리','녹제거','녹막이','방청')),
    'scaffold': ('비계', ('비계',)),
    'pump': ('펌프', ('펌프',)),
}


def normal(text):
    text = norm(text)
    for target, aliases in ALIASES.items():
        for alias in aliases:
            text = text.replace(alias, target)
    return re.sub(r'파이프(?=교체|철거|해체|취외|탈거|설치|재설치|원복)', '배관', text)


def without_pump_location(text):
    return re.sub(r'펌프(?:실|(?:흡입|토출)(?:측|부))', '', text)


def compound_coating(name):
    text = norm(re.sub(r'[/+,·&]', ' 및 ', name))
    prep = r'바탕(?:만들기|처리)'
    paint = r'(?:도장|붓칠|롤러칠|페인트)'
    join = r'(?:및|과|와|후).*'
    return bool(re.search(f'{prep}{join}{paint}|{paint}{join}{prep}', text))


def work_targets(name):
    found = set()
    for part in re.split(r'[,/+·&]|\s+(?:및|와|과|또는|그리고)\s+', name):
        text = without_pump_location(normal(part))
        text = re.sub(r'(?:배관|밸브|펌프|비계)(?:의)?(?:지지|고정|설치|보호|취부)용(?=.+)', '', text)
        types = {k for k,(_,words) in WORK_TARGETS.items() if any(word in text for word in words)}
        if types & {'metal','insulation','coating','scaffold'} and not re.search(r'배관(?:설치|용접|해체|교체|취부).+', text):
            types.discard('pipe')  # The pipe is the supported, insulated or painted object in this phrase.
        if types & {'insulation','coating'} and not re.search(r'밸브(?:설치|해체|교체|취부).+', text):
            types.discard('valve')
        if 'scaffold' in types:
            types.discard('metal')
        if 'coating' in types and not any(x in text for x in ('제작','그레이팅설치','난간설치','지지대설치')):
            types.discard('metal')
        found.update(types)
    return tuple(key for key in WORK_TARGETS if key in found)


DIVISION_FOOTER = re.compile(r'^\s*(\d+)\s+([가-힣]+부문)\s*$')
CHAPTER_LINE = re.compile(r'^\s*제\s*(\d+)\s*장\s+(.+?)\s{2,}(\d+)\s*$')
CHAPTER_FOOTER = re.compile(r'^\s*제\s*(\d+)\s*장\s+(.+?)\s+(\d+)\s*$')


def chapter_ranges(pages, first):
    """Align the printed contents to PDF pages using corroborating body folios."""
    offsets, footers = Counter(), {}
    for page, text in pages.items():
        if page < first:
            continue
        line = text.strip().split('\n')[-1]
        if match := DIVISION_FOOTER.fullmatch(line):
            offsets[page - int(match[1])] += 1
        elif match := CHAPTER_FOOTER.fullmatch(line):
            offsets[page - int(match[3])] += 1
            footers[page] = int(match[1]), norm(match[2])
    if not offsets:
        return []
    offset, frequency = offsets.most_common(1)[0]
    if frequency < 2 or frequency * 2 <= sum(offsets.values()):
        return []
    division, ranges = '', []
    for page in sorted(p for p in pages if p < first):
        for line in pages[page].splitlines():
            if re.fullmatch(r'[가-힣]+부문', line.strip()):
                division = line.strip()
            elif division and (match := CHAPTER_LINE.fullmatch(line)):
                start, number = int(match[3]) + offset, int(match[1])
                ranges.append((start, division, number, f'제{number}장 {match[2]}', norm(match[2])))
    starts = [r[0] for r in ranges]
    if (not starts or starts != sorted(set(starts)) or starts[0] < first or starts[-1] > max(pages)
            or sum(footers.get(p) == (n, title) for p, _, n, _, title in ranges) < 2):
        return []
    return ranges


@lru_cache(maxsize=3)
def catalog(path, stamp, document_hash):
    with closing(sqlite3.connect(Path(path).as_uri()+'?mode=ro', uri=True)) as db:
        if not db.execute('SELECT 1 FROM metadata WHERE hash=?',(document_hash,)).fetchone():
            raise ValueError('검색 DB 버전이 다릅니다.')
        pages = dict(db.execute('SELECT page,text FROM pages'))
        heads = list(db.execute('SELECT page,y,code,title FROM headings ORDER BY page,y'))
    ranges = chapter_ranges(pages, heads[0][0]) if heads else []
    starts = [r[0] for r in ranges]
    # Match a heading at the beginning of a line; a reference inside a note is not a boundary.
    positions = []
    for page, y, code, title in heads:
        matches = list(re.finditer(r'(?m)^[ \t]*'+re.escape(code)+r'(?=\s)[^\n]*', pages[page]))
        exact = [m for m in matches if norm(title.split("('")[0]) in norm(m[0])]
        selected = exact if exact else matches
        positions.append(selected[0].start() if len(selected)==1 else None)
    rows = []
    for i,(p,y,code,title) in enumerate(heads):
        end = heads[i+1][0] if i+1<len(heads) else max(pages)
        stop = positions[i+1] if i+1<len(heads) else len(pages[end])
        scope = ''
        if positions[i] is not None and stop is not None:
            chunks = [pages[n] for n in range(p,end+1)]
            chunks[-1] = chunks[-1][:stop]
            chunks[0] = chunks[0][positions[i]:]
            scope = '\n'.join(chunks)
        number = int(code.split('-')[0])
        division = chapter = ''
        if at := bisect_right(starts, p):
            _, division, expected, label, _ = ranges[at - 1]
            if number == expected:
                chapter = label
        else:
            last = pages[p].strip().split('\n')[-1]
            if match := DIVISION_FOOTER.fullmatch(last):
                division = match[2]
            if (match := CHAPTER_FOOTER.fullmatch(last)) and int(match[1]) == number:
                chapter = f'제{number}장 {match[2]}'
        rows.append((p,y,code,title,normal(title.split("('")[0]),normal(scope),
                     division,chapter,scope))
    owners = defaultdict(list)
    for p,_,code,title,*_ in rows:
        label = normal(title[len(code):].split("('")[0])
        owners[code].append((p,label))
    linked = []
    for row in rows:
        refs = set()
        for m in re.finditer(r'(?<![\d-])(\d+-\d+-\d+)(?![\d-])', row[-1]):
            ref = m[1]
            if ref == row[2]:
                continue
            choices = owners[ref]
            tail = normal(row[-1][m.end():m.end()+80])
            named = [p for p,label in choices if label and tail.startswith(label)]
            if len(named)==1:
                refs.add((named[0],ref))
            elif len(choices)==1:
                refs.add((choices[0][0],ref))
        linked.append((*row,tuple(sorted(refs))))
    return linked


def search(index_path, name, terms, family=None, document_hash=PDF_HASH, work_target=None):
    path = Path(index_path).resolve()
    stamp = path.stat()
    identity = stamp.st_mtime_ns, stamp.st_ctime_ns, stamp.st_size
    return deepcopy(rank(str(path), identity, name, tuple(terms.items()),
                         family if family != 'hold' else None, document_hash, work_target))


def browse(index_path, document_hash=PDF_HASH):
    path = Path(index_path).resolve()
    stamp = path.stat()
    identity = stamp.st_mtime_ns, stamp.st_ctime_ns, stamp.st_size
    return [dict(page=p, y=y, code=code, title=title, division=division,
                 chapter=chapter, review=['원문과 작업 적용 조건을 대조하세요.'])
            for p,y,code,title,_,_,division,chapter,_,_ in catalog(str(path), identity, document_hash)]


@lru_cache(maxsize=32)
def rank(path, stamp, name, terms, family, document_hash, work_target=None):
    q = without_pump_location(normal(name))
    exact_code = re.fullmatch(r'\d{1,2}-\d{1,2}-\d{1,2}', name.strip())
    objects = [o for o in OBJECTS if o in q]
    work = work_targets(name)
    requested = (work_target,) if work_target in work else work
    # Scope scores distinguish the work from context without removing related candidates.
    materials = [m for m in MATERIALS if m in q]
    # A material alone (강관비계, PVC덕트) does not mean pipe work.
    pipe = not objects and 'pipe' in requested
    intent = classify(name)
    phase = {'remove':'해체','install':'설치','both':'교체','ambiguous':'교체'}.get(intent, '보수' if '보수' in q else '')
    preferred_removal = removal_candidate(name)
    facility = is_facility(name)
    diameter = re.search(r'(\d+(?:\.\d+)?)\s*(?:a\b|mm|㎜)',name,re.I)
    words = [(normal(k), w) for k, w in terms if k != '펌프' or '펌프' in q]
    adhesive_pvc = pipe and 'pvc' in q and '접착' in q and not any(m in q for m in ('고무링','캡조임'))
    plant_pipe = pipe and intent=='install' and any(x in q for x in ('발전소','플랜트')) and not any(
        x in q for x in ('기계실','매설','합금','스테인','동관','pvc'))
    steel_preparation = any(x in q for x in ('바탕처리','바탕만들기','녹제거'))
    result = []
    for p,y,code,title,t,body,division,chapter,scope,refs in catalog(path,stamp,document_hash):
        if exact_code and code != exact_code[0]:
            continue
        word_score = sum(w for k,w in words if k in t)
        target = any(o in t for o in objects) or bool(pipe and any(s in t for s in ('배관','수도관','관부설','관접합')))
        related = any(o in body for o in objects) or bool(pipe and any(m in body for m in materials))
        scoped_title = bool(requested and set(requested).intersection(work_targets(t)))
        if facility and not exact_code and (code=='4-6-7' or
                any(x in t for x in ('교량','교상')) and not any(x in q for x in ('교량','철도','궤도'))):
            continue
        verified_removal = preferred_removal==code and division=='유지관리부문'
        steel_task = facility or any(s in q for s in ('잡철물','난간','규격철물'))
        facility_steel = steel_task and 'metal' in requested and code=='9-1-2' and division=='기계설비부문'
        if not exact_code and 'coating' in requested and 'metal' not in requested and code=='9-1-2':
            continue
        if not exact_code and not target and not word_score and not related and not scoped_title and not verified_removal and not facility_steel:
            continue
        score = word_score + 32*target + 4*related + (50 if exact_code else 0)
        score += 180*verified_removal + 100*facility_steel
        if plant_pipe and code=='13-1-1' and division=='기계설비부문':
            score+=110
        if (steel_preparation and code=='11-1-3' or '녹막이' in q and code=='11-2-6') and division=='건축부문':
            score+=95
        if requested and not exact_code:
            score += 60 if scoped_title else -28
            if scoped_title and division=='기계설비부문' and any(word in q for word in ('배관','펌프','밸브','설비')):
                score += 12
        # Ignore a trailing variant such as '(인력)': 2-7-2 and 2-7-3 must tie when the method is not given.
        if normal(re.sub(r'\([^()]*\)\s*$', '', title[len(code):].split("('")[0])) == q:
            score += 20
        if objects and not target:
            score -= 15
            # Existing vocabulary includes indirect tasks (e.g. fittings and removal).
            if word_score and division in ('기계설비부문','유지관리부문'):
                score += 15
        if any(o in norm(name) and o in norm(title) for o in objects):
            score += 15
        if '취부' in q and '취부' in t:
            score += 12
        if target and q.startswith('일반밸브') and '일반밸브' in t:
            score += 12
        if pipe and not target:
            score -= 22
        for m in materials:
            score += 13 if m in body or m in t else -17
        for method in METHODS:
            if method in q:
                score += 18 if method in t else 9 if method in body else -8
        if adhesive_pvc:
            if '접착제접합및배관' in t:
                score += 80
            elif '고무링' in t or '캡조임' in t:
                score -= 40
        removal = '해체' in t
        install = any(a in t for a in ('설치','접합','취부','부설','배관','보온'))
        if phase in ('해체','설치'):
            score += (19 if removal else -12) if phase=='해체' else (-20 if removal and '설치' not in t else 8*install)
        if phase=='교체' and ('교체' in t or removal):
            score += 5
        if phase=='보수' and '보수' in t:
            score += 15
        if '일반' in q and '일반' in t:
            score += 8
        score += sum(12 for word in ('제작','녹막이','유성','바탕') if word in q and word in t)
        score += sum(8 for context in (division,chapter) if context and normal(context) in q)
        if score <= 0:
            continue
        conditions = []
        if verified_removal:
            conditions.append('철거 대상·재질 및 재사용 여부 확인' + (' · 기준 설치품과 주석 대조' if code=='4-1-7' else ''))
        if facility_steel:
            conditions.append('설치 유형, 철재량(t)과 감독자 적용 근거 확인')
        if exact_code: conditions.append('같은 번호의 부문·제목과 작업 조건 확인')
        elif len(work)>1 and work_target not in work: conditions.append('실제 시공할 작업 종류를 선택해 대상과 공법 확인')
        elif requested and not scoped_title: conditions.append('작업 대상과 원문 범위 대조')
        elif not target: conditions.append('관련 본문·제목의 간접 일치')
        if adhesive_pvc and ('고무링' in t or '캡조임' in t):
            conditions.append('입력한 접착 방식과 다른 고무링 접합')
        if phase=='교체': conditions.append('설치·해체 범위를 각각 확인')
        if phase=='보수' and '보수' not in t: conditions.append('신설·철거와 보수 범위 구분')
        if pipe and not any(m in q for m in METHODS): conditions.append('접합 방식과 배관 조건 확인')
        if code == '13-1-3' and p == 790:
            conditions.append('Screwed · Welder-Back Screwed · Flange 중 연결 형식과 구경·사용압력의 원문 열 확인')
            conditions.append('직종 공량 단위와 적용 범위 검토 후 등록 · 현재 계산 보류')
        if materials and not all(m in body or m in t for m in materials): conditions.append('재질 근거 미확인')
        if diameter and re.search(r'규\s*격\s*\(\s*(?:㎜|mm)',scope,re.I):
            table = scope.split('[주]',1)[0]
            sizes = re.findall(r'(?m)^[ \t]*[øØ]?(\d+)[ \t]{2,}(?=\d)',table)
            if sizes and float(diameter[1]) > max(map(int,sizes)):
                conditions.append('추출한 규격 행의 최대값 초과 · 적용 보류')
        if ('해체' == phase and not removal) or ('설치' == phase and removal and '설치' not in t):
            conditions.append('작업 구분 불일치')
        if re.search(r'\d+\s*(?:[aA]\b|mm|㎜|㎡|m\b)',name): conditions.append('규격·단위 및 원문 표 적용 행 확인')
        if any(method in t and method not in q for method in METHODS):
            conditions.append('원문 방법·형식 확인')
        if not scope: conditions.append('본문 경계 확인 필요')
        result.append(dict(page=p,y=y,code=code,title=title,score=score,division=division,chapter=chapter,
                           # A search hit is never a fit judgment (D51). A pilot rule is labelled only when this
                           # work item is routed to it, i.e. when it will really be used for calculation.
                           status='계산 규칙 등록' if family and REGISTERED.get((p,code))==family else '관련 검토 후보' if conditions else '직접 일치 후보',review=conditions,
                           applicability='판단불가' if conditions else '원문 조건 확인 필요',
                           reference_targets=refs))
    if result and objects:
        direct = max(result,key=lambda r:r['score'])
        for row in result:
            if (row['division'] != direct['division'] and
                any(o in norm(name) and o in norm(direct['title']) and o in normal(row['title'])
                    and o not in norm(row['title']) for o in objects)):
                row['score'] -= 48
                row['status'] = '관련 검토 후보'
                row['applicability'] = '판단불가'
                row['review'].append('다른 부문의 동의어 · 대상 구조물 확인')
    if result and phase in ('교체','해체'):
        direct = max(result,key=lambda r:r['score'])
        for row in result:
            if (direct['page'],direct['code']) in row['reference_targets'] and row['review']:
                row['score'] += 4
                row['review'].append('연관 번호의 부문·제목과 개별 해체품 우선 여부 확인')
    return sorted(result,key=lambda r:(-r['score'],r['page'],r['y']))
