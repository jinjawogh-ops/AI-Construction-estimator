"""TASK-005A: the Construction Association of Korea (CAK) half-year wage report -> existing wage-version format.

The PDF (word coordinates; the value column is chosen by its date header, never by position) and the
HWPX attachment of the same post (XML table cells) must agree on every job code, name, mark and
half-year value, and the structural checks must pass. Nothing is registered here: a person reviews the
dataset and imports it with `labor_engine.py import-wages <file> --confirm-reviewed`.
Downloaded files are untrusted data: they are only parsed, never executed.
"""
from __future__ import annotations
import argparse, hashlib, json, re, sys, unicodedata, urllib.parse, urllib.request, zipfile
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET
import fitz

HOST = 'www.cak.or.kr'
LIST_URL = f'https://{HOST}/lay1/bbs/S1T41C42/A/14/list.do'
POST_URL = f'https://{HOST}/lay1/bbs/S1T41C42/A/14/view.do?article_seq=160598'  # 2026 second half
USER_AGENT = 'LocalEstimateSourceProbe/0.2'
DATE_HEADER = re.compile(r'20\d\d\.\d{1,2}\.1')
CODE = re.compile(r'\*{0,2}\d{4}')
CATEGORY_LABELS = ('일반공사직종', '광전자직종', '국가유산직종', '원자력직종', '기타직종')
DASHES = ('-', '–', '—', '−', 'ㅡ')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compact(text):
    return ''.join(unicodedata.normalize('NFKC', text or '').split())


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- the two representations

def pdf_rows(path):
    """({code: {mark, name, values{date: raw}, pdf_page, printed_page, row}}, header dates, whole text)."""
    rows, headers, texts, units = {}, None, [], False
    with fitz.open(path) as doc:
        for number, page in enumerate(doc, 1):
            texts.append(page.get_text(sort=True))
            words = page.get_text('words')
            heads = [w for w in words if DATE_HEADER.fullmatch(w[4])]
            if not heads:
                continue
            top = min(w[1] for w in heads)
            heads = sorted((w for w in heads if abs(w[1] - top) < 3), key=lambda w: w[0])
            dates = [w[4] for w in heads]
            centers = [(w[0] + w[2]) / 2 for w in heads]
            if len(dates) < 2:
                continue
            left = centers[0] - (centers[1] - centers[0]) / 2
            codes = [w for w in words if CODE.fullmatch(w[4]) and w[2] < left and w[1] > heads[0][3]]
            if len(codes) < 10:
                continue  # the average-wage history table also has date headers
            require(headers in (None, dates), f'PDF {number}쪽의 날짜 머리글이 다른 쪽과 다릅니다.')
            headers = dates
            units = units or '단위:원' in compact(texts[-1])
            footer = re.findall(r'-\s*(\d+)\s*-', texts[-1])
            used = set()
            for order, cw in enumerate(sorted(codes, key=lambda w: w[1]), 1):
                middle = (cw[1] + cw[3]) / 2
                line = sorted((w for w in words if abs((w[1] + w[3]) / 2 - middle) < 4), key=lambda w: w[0])
                name = compact(''.join(w[4] for w in line if w[0] >= cw[2] - 1 and (w[0] + w[2]) / 2 < left))
                values = {}
                for w in line:
                    x = (w[0] + w[2]) / 2
                    if x >= left:
                        d = dates[min(range(len(dates)), key=lambda i: abs(centers[i] - x))]
                        require(d not in values, f'{cw[4]} {d} 칸에 값이 둘입니다.')
                        values[d] = compact(w[4])
                        used.add(tuple(w[:4]))
                code = cw[4].lstrip('*')
                require(code not in rows, f'중복 직종코드: {code}')
                require(name and set(values) == set(dates), f'{code} 행의 직종명 또는 날짜별 값이 누락됐습니다.')
                rows[code] = {'mark': cw[4][:-4], 'name': name, 'values': values, 'pdf_page': number,
                              'printed_page': int(footer[-1]) if footer else None, 'row': order}
            bottom = max(w[3] for w in codes)
            stray = [w[4] for w in words if (w[0] + w[2]) / 2 >= left and heads[0][3] < w[1] <= bottom
                     and re.fullmatch(r'[\d,]+', w[4]) and tuple(w[:4]) not in used]
            require(not stray, f'PDF {number}쪽에 어느 직종에도 속하지 않는 금액이 있습니다: {stray[:3]}')
    require(rows and headers, '개별 직종 노임단가 표를 찾지 못했습니다.')
    require(units, '표의 금액 단위(원) 표시를 확인하지 못했습니다.')
    return rows, headers, '\n'.join(texts)


def hwpx_rows(path, dates):
    rows = {}
    with zipfile.ZipFile(path) as z:
        require(sum(i.file_size for i in z.infolist()) < 50_000_000, 'HWPX 압축 해제 크기가 비정상입니다.')
        for part in sorted(n for n in z.namelist() if re.fullmatch(r'Contents/section\d+\.xml', n)):
            for table in (e for e in ET.fromstring(z.read(part)).iter() if e.tag.endswith('}tbl')):
                for tr in (c for c in table if c.tag.endswith('}tr')):
                    cells = [compact(''.join(t.text or '' for t in tc.iter() if t.tag.endswith('}t')))
                             for tc in tr if tc.tag.endswith('}tc')]
                    if len(cells) == 2 + len(dates) and CODE.fullmatch(cells[0]):
                        code = cells[0].lstrip('*')
                        require(code not in rows, f'HWPX 중복 직종코드: {code}')
                        rows[code] = {'mark': cells[0][:-4], 'name': cells[1], 'values': dict(zip(dates, cells[2:]))}
    return rows


def amount(raw):
    if raw in DASHES:
        return None
    require(re.fullmatch(r'\d{1,3}(,\d{3})+', raw), f'원 단위 금액 형식이 아닙니다: {raw!r}')
    value = int(raw.replace(',', ''))
    require(50_000 <= value <= 2_000_000, f'일 노임 범위를 벗어난 값(단위 오류 가능): {value}')
    return value


# ---------------------------------------------------------------- checks

def published_averages(text, header):
    """The report's own category averages for one publication date (first row of the history table)."""
    y, m, d = header.split('.')
    found = re.search(rf'{y}\.\s*{m}\.\s*{d}\s*\(\d{{4}}년\s*\d{{1,2}}월\)\s+((?:\d{{3}},\d{{3}}\s+){{5}}\d{{3}},\d{{3}})', ' '.join(text.split()))
    return [int(v.replace(',', '')) for v in found.group(1).split()] if found else None


def build_dataset(pdf, hwpx, effective_date=None, checked_as_of=None, source_url=POST_URL):
    rows, dates, text = pdf_rows(pdf)
    flat = compact(text)
    order = [tuple(map(int, d.split('.'))) for d in dates]
    require(order == sorted(order, reverse=True) and len(set(order)) == len(order), 'PDF 직종 표의 적용일 열 순서를 확인할 수 없습니다.')
    try:
        effective = date(*order[0])
    except ValueError:
        raise ValueError(f'PDF 직종 표의 최신 열 {dates[0]}이 유효한 날짜가 아닙니다.') from None
    if effective_date:
        require(effective_date == effective.isoformat(), f'요청 적용일 {effective_date}은 표의 최신 열({dates[0]})이어야 합니다.')
    effective_date = effective.isoformat()
    wanted = dates[0]
    half = {1: '상반기', 9: '하반기'}.get(effective.month)
    require(half and f'{effective.year}년{half}적용' in flat, '표지의 적용 반기와 적용일이 맞지 않습니다.')
    require('1일8시간기준' in flat and re.search(r'잠수부는?6시간', flat), '일 기준시간(8시간, 잠수부 6시간) 근거를 확인하지 못했습니다.')
    stated = re.findall(r'전체직종\((\d{2,3})\)', flat) + re.findall(r'(\d{2,3})개직종으로조사', flat)
    require(stated and len(rows) == int(stated[0]), f'직종 수 {len(rows)}가 원문의 {stated[:1]}개와 다릅니다.')
    names = [compact(r['name']).casefold() for r in rows.values()]
    require(len(set(names)) == len(names), '중복 직종명이 있습니다.')
    ranges = []
    for label in CATEGORY_LABELS:
        found = re.search(label + r':직종번호(\d{4})[∼~～-](\d{4})번', flat)
        require(found, f'{label} 직종번호 범위를 찾지 못했습니다.')
        lo, hi = int(found.group(1)), int(found.group(2))
        missing = [c for c in range(lo, hi + 1) if str(c) not in rows]
        require(not missing, f'{label} 누락 코드: {missing[:5]}')
        ranges.append((label, lo, hi))
    require(sum(hi - lo + 1 for _, lo, hi in ranges) == len(rows), '직종 분류 범위 밖의 코드가 있습니다.')
    for code, r in rows.items():
        current = amount(r['values'][wanted])
        for d in dates:
            amount(r['values'][d])
        require((r['mark'] == '**') == (current is None), f'{code}의 미조사 표시(**)와 금액이 맞지 않습니다.')

    checks = [f'PDF {len(rows)}직종 = 원문 표기 수, 코드·직종명 중복 0, 분류 범위 누락 0', '금액 단위 원, 값 범위 및 ** 표시 일치']
    averages = published_averages(text, wanted)
    require(averages, '원문 분류별 평균임금을 찾지 못했습니다.')
    verified = []
    for (label, lo, hi), published in zip(ranges, averages[1:]):
        values = [amount(rows[str(c)]['values'][wanted]) for c in range(lo, hi + 1)]
        if all(v is not None for v in values):  # categories with unsurveyed jobs include estimates not in this table
            mean = int((Decimal(sum(values)) / len(values)).quantize(Decimal(1), ROUND_HALF_UP))
            require(mean == published, f'{label} 평균 {mean} ≠ 원문 {published}: 열 또는 값 추출 오류')
            verified.append(label)
    require(verified, '평균임금으로 검산할 수 있는 분류가 없습니다.')
    checks.append(f'원문 분류 평균임금 일치({wanted} 열): ' + ', '.join(verified))

    documents = [{'file': Path(pdf).name, 'sha256': sha256(pdf)}]
    if hwpx is not None:
        other = hwpx_rows(hwpx, dates)
        require(set(other) == set(rows), f'HWPX 직종코드가 PDF와 다릅니다: {sorted(set(other) ^ set(rows))[:5]}')
        diff = [(c, k) for c, r in rows.items() for k in ('mark', 'name') if r[k] != other[c][k]]
        diff += [(c, d) for c, r in rows.items() for d in dates if amount(r['values'][d]) != amount(other[c]['values'][d])]
        require(not diff, f'PDF와 HWPX가 다릅니다: {diff[:5]}')
        documents.append({'file': Path(hwpx).name, 'sha256': sha256(hwpx)})
        checks.append(f'PDF ↔ HWPX 전 항목 일치: {len(rows)}직종 × (표시·직종명·{len(dates)}개 반기 값)')

    rates = []
    for code in sorted(rows):
        r = rows[code]
        value = amount(r['values'][wanted])
        rates.append({'code': code, 'name': r['name'], 'krw_per_day': value,
                      'hours_per_day': 6 if r['name'] == '잠수부' else 8,
                      'flag': 'unreported' if value is None else 'limited_sample' if r['mark'] == '*' else 'normal',
                      'evidence': f"PDF {r['pdf_page']}쪽(인쇄 {r['printed_page']}) Ⅲ.개별직종노임단가 표 {r['row']}번째 행(직종번호 {r['mark']}{code}), '{wanted}' 열"})
    title = re.search(r'(\d{4}년 [상하]반기 적용)', ' '.join(text.split()))
    return {'publisher': '대한건설협회', 'title': f'{title.group(1) if title else ""} 건설업 임금실태조사 보고서(시중노임단가)',
            'effective_date': effective_date, 'checked_as_of': checked_as_of or date.today().isoformat(), 'source_url': source_url,
            'evidence_note': f"공식 게시물 첨부 문서에서 자동 추출·자동 검증({len(rates)}직종). 적용 전 사람이 원문과 대조해야 한다. "
                             + ('HWPX 대조 일치.' if hwpx is not None else 'HWPX 대조 없음(PDF 단독).'),
            'source': {'documents': documents, 'column_headers': dates, 'selected_column': wanted, 'unit': '원/일',
                       'checks': checks, 'hwpx_cross_checked': hwpx is not None},
            'rates': rates}


def compare(old, new):
    """Every job of an already registered version against the new dataset (no change is applied)."""
    by_code = {r['code']: r for r in new['rates']}
    differences, same = [], 0
    for r in old['rates']:
        n = by_code.get(r['code'])
        if n is None:
            differences.append({'code': r['code'], 'name': r['name'], 'reason': '새 자료에 코드 없음'})
        elif (compact(n['name']), n['krw_per_day'], n['hours_per_day'], n['flag']) != (compact(r['name']), r['krw_per_day'], r['hours_per_day'], r['flag']):
            differences.append({'code': r['code'], 'old': r, 'new': n})
        else:
            same += 1
    return {'old_title': old['title'], 'old_effective_date': old['effective_date'], 'new_effective_date': new['effective_date'],
            'same_effective_date': old['effective_date'] == new['effective_date'], 'old_jobs': len(old['rates']),
            'new_jobs': len(new['rates']), 'identical': same, 'differences': differences,
            'added_jobs': len({r['code'] for r in new['rates']} - {r['code'] for r in old['rates']})}


# ---------------------------------------------------------------- reviewed registration (TASK-006A screen)

REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS wage_reviews (
    review_id INTEGER PRIMARY KEY, version_id TEXT NOT NULL,
    reviewer TEXT NOT NULL CHECK(length(trim(reviewer))>0), reviewed_at TEXT NOT NULL, note TEXT NOT NULL,
    documents_json TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS wage_reviews_no_update BEFORE UPDATE ON wage_reviews
BEGIN SELECT RAISE(ABORT,'wage review records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS wage_reviews_no_delete BEFORE DELETE ON wage_reviews
BEGIN SELECT RAISE(ABORT,'wage review records are immutable'); END;
"""


def migrate(path):
    from standard_rules import migrate as migrate_base
    return migrate_base(path, 'wage_reviews', REVIEW_SCHEMA)


def rate_key(payload):
    return (payload['effective_date'], sorted((r['code'], compact(r['name']), r['krw_per_day'], r['hours_per_day'], r['flag']) for r in payload['rates']))


def validate_dataset(data):
    """Every check labor_engine applies, run against a throwaway in-memory database."""
    from labor_engine import connect, register_wages
    with closing(connect(':memory:')) as memory:
        register_wages(memory, data, reviewed=True)
    return data


def register_reviewed(con, data, reviewer, confirmed, note=''):
    """Register after a person reviewed it. The same rates are never added twice as a second version."""
    from labor_engine import register_wages, read_version
    require(isinstance(reviewer, str) and reviewer.strip() and len(reviewer) <= 100, '검토자 이름이 필요합니다.')
    require(confirmed is True, '원문과 직접 대조했는지 확인해야 등록할 수 있습니다.')
    validate_dataset(data)
    for row in con.execute('SELECT * FROM wage_versions').fetchall():
        require(rate_key(read_version(row)) != rate_key(data), f"같은 적용일·같은 노임이 이미 등록돼 있습니다(버전 {row['version_id'][:12]}).")
    version = register_wages(con, data, reviewed=True)
    with con:
        con.execute('INSERT INTO wage_reviews(version_id,reviewer,reviewed_at,note,documents_json) VALUES (?,?,?,?,?)',
                    (version, reviewer.strip(), datetime.now(timezone.utc).isoformat(), str(note or '')[:500],
                     json.dumps((data.get('source') or {}).get('documents', []), ensure_ascii=False)))
    return version


# ---------------------------------------------------------------- official download (public post only)

class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items, self._open = [], None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            d = dict(attrs)
            self._open = [d.get('href') or '', d.get('onclick') or '', '']

    def handle_data(self, data):
        if self._open:
            self._open[2] += data

    def handle_endtag(self, tag):
        if tag == 'a' and self._open:
            self.items.append(tuple(self._open))
            self._open = None


def http_get(url, limit=20_000_000, referer=None, timeout=60):
    parts = urllib.parse.urlparse(url)
    require(parts.scheme == 'https' and parts.hostname == HOST, '대한건설협회 공식 주소(https)만 허용합니다.')
    headers = {'User-Agent': USER_AGENT}
    if referer:
        headers['Referer'] = referer
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
        require(urllib.parse.urlparse(r.geturl()).hostname == HOST, '다른 주소로 이동한 응답은 사용하지 않습니다.')
        data = r.read(limit + 1)
    require(len(data) <= limit, '응답이 허용 크기를 넘었습니다.')
    return data


def attachments(post_html):
    """{'pdf'|'hwpx': (download url, label)} from the public post's attachment list."""
    parser = _Links()
    parser.feed(post_html)
    labels = {m.group(1): label.strip() for href, onclick, label in parser.items
              for m in [re.search(r"fnFileView\('attach',\s*'([\w-]+\.(?:pdf|hwpx))'\)", onclick)] if m}
    out = {}
    for href, _, _ in parser.items:
        m = re.fullmatch(r'/download\.do\?uuid=([\w-]+\.(pdf|hwpx))', href)  # /download.do is not under a robots-disallowed folder
        if m and m.group(1) in labels:
            out[m.group(2)] = (f'https://{HOST}{href}', labels[m.group(1)])
    return out


def fetch(folder, post_url=POST_URL, get=http_get):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)  # a new empty directory for untrusted downloads
    found = attachments(get(post_url).decode('utf-8', 'replace'))
    require('pdf' in found, '게시물에서 PDF 첨부를 찾지 못했습니다. 브라우저로 내려받아 extract에 지정하세요.')
    saved = {}
    for kind, (url, label) in sorted(found.items()):
        data = get(url, referer=post_url)
        require(data[:5] == b'%PDF-' if kind == 'pdf' else data[:2] == b'PK', f'{kind} 첨부 형식이 아닙니다.')
        path = folder / f'cak_wage.{kind}'
        path.write_bytes(data)
        saved[kind] = {'path': str(path), 'label': label, 'sha256': sha256(path)}
    return saved


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('fetch', help='download the PDF and HWPX attachments of an official post into a new folder')
    a.add_argument('folder', type=Path); a.add_argument('--post', default=POST_URL)
    a = sub.add_parser('extract')
    a.add_argument('--pdf', type=Path, required=True); a.add_argument('--hwpx', type=Path)
    a.add_argument('--effective', required=True); a.add_argument('--source-url', default=POST_URL); a.add_argument('--out', type=Path, required=True)
    a = sub.add_parser('compare', help='compare a dataset with every wage version registered in a database')
    a.add_argument('--db', type=Path, required=True); a.add_argument('dataset', type=Path)
    args = parser.parse_args()
    if args.cmd == 'fetch':
        print(json.dumps(fetch(args.folder, args.post), ensure_ascii=False, indent=1))
    elif args.cmd == 'extract':
        data = build_dataset(args.pdf, args.hwpx, args.effective, source_url=args.source_url)
        with args.out.open('x', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        print(f"{len(data['rates'])}직종 추출. 등록 전 원문 대조 후: python labor_engine.py --db <DB> import-wages {args.out} --confirm-reviewed")
        for c in data['source']['checks']:
            print(' ', c)
    else:
        from labor_engine import connect, read_version
        new = json.loads(args.dataset.read_text(encoding='utf-8'))
        with closing(connect(args.db)) as con:
            versions = [read_version(r) for r in con.execute('SELECT * FROM wage_versions ORDER BY effective_date')]
        print(json.dumps([compare(v, new) for v in versions], ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
