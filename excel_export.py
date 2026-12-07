"""v0.6 editable local Excel export from a v0.5 immutable direct-cost run.
Uses openpyxl only. Formula caches are baseline engine outputs (not an Excel runtime).
Unknown values remain unresolved. No external workbook links or remote calls.
"""
from __future__ import annotations
import argparse, json, math, os, re, tempfile, zipfile
from unicodedata import east_asian_width
from collections import defaultdict
from contextlib import closing
from decimal import Decimal as D, localcontext
from pathlib import Path
from xml.etree import ElementTree as ET
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side, Protection
from openpyxl.comments import Comment
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule
from openpyxl.utils import get_column_letter as L
from openpyxl.workbook.properties import CalcProperties
from material_engine import connect, save_run, load_json, PDF_HASH, BASE
from labor_engine import norm_role
from general_conditions import LABELS
from quantity_calc import work_conversion, shift_work_quantity

ENGINE='0.6.0-test'
UNKNOWN='미확정'
SHEETS=['산출집계표','경비','재료비','공량산출','물량집계','물량산출','노임단가(협회참조)','검토근거']
SUMMARY,EXP,MAT,LAB,QSUM,QTY,WAGE,REV=SHEETS
DIMS='치수산출'  # TASK-007: added after the 8 sheets only when an item uses dimension rows
DIMCOLS={'length':{'length':'F'},'area':{'width':'F','length':'G'},'scaffold':{'length':'F','bottom':'G','top':'H'},
         'plate_weight':{'width':'F','length':'G'},'grating_weight':{'width':'F','length':'G'},'insulation_volume':{'length':'F'}}
PHASE={'install':'설치','remove':'해체','install_remove':'설치·해체'}
MONEY='#,##0;[Red](#,##0);"-"'
QFMT='#,##0.0000;[Red](#,##0.0000);"-"'
PRICEFMT='#,##0.00####;[Red](#,##0.00####);"-"'
RATE='0.0%'
NAVY='233D56'; LIGHT='E8EFF5'; BLUE='075DA9'; ORANGE='A54B00'; GREEN='17673B'; GRAY='596B7A'
NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
EDITABLE='editable'
PROTECTED='protected'
CONDITION_LABELS={
    'method':'시공 방식','phase':'작업 범위','height_m':'작업 높이(m)','protection_net':'보호망 설치',
    'same_quantity':'설치·해체 물량 동일','special':'특수 작업조건','install_m2':'설치 물량(㎡)',
    'remove_m2':'해체 물량(㎡)','quantity_m':'작업 물량(m)','diameter_mm':'구경(mm)',
    'thickness_mm':'두께(mm)','material':'재질','reuse':'재사용','cut_removal':'절단 해체',
    'equipment_spec':'장비 규격','quantity':'작업 물량','quantity_unit':'물량 단위',
    'rule_qty':'품셈 적용 물량','install_qty':'설치 물량','remove_qty':'철거 물량',
}
ANSWER_LABELS={'manual':'인력 시공','lifting':'양중장비 사용','both':'설치 및 해체',
               'install':'설치만','remove':'해체만','none':'해당 없음','unknown':'확인 필요',
               'indoor':'옥내','outdoor':'옥외'}
SHA256_TEXT=re.compile(r'(?<![\w])[0-9a-f]{64}(?![\w])',re.I)


def output_mode(value):
    if value not in (EDITABLE, PROTECTED):
        raise ValueError('Excel 출력 방식을 선택하세요.')
    return value


def readable_answer(value):
    if isinstance(value,bool):return '예' if value else '아니오'
    if isinstance(value,list):return ' / '.join(readable_answer(v) for v in value)
    if value is None or value=='':return '미확정'
    return ANSWER_LABELS.get(str(value),str(value))

def ref(sheet, coord): return "'"+sheet.replace("'","''")+"'!"+coord

def val(v):
    if v is None: return UNKNOWN
    return v

def num(v):
    if v is None:return None
    n=D(str(v))
    # Excel has 15 significant digits. Reject implausible/nonrepresentable inputs, not silently coerce.
    if not n.is_finite() or abs(n)>D('1e13'):raise ValueError('Excel numeric range exceeded')
    return int(n) if n==n.to_integral_value() else float(n)

def pos(*refs, zero=False):
    op='>=' if zero else '>'
    return 'AND('+','.join(x for r in refs for x in ('ISNUMBER('+r+')',r+op+'0'))+')'

def guarded(condition, expression):return '=IFERROR(IF('+condition+','+expression+',"'+UNKNOWN+'"),"'+UNKNOWN+'")'

def displayed_text(cell,value):
    if value is None:
        return f'ISBLANK({cell})'
    # Excel limits each formula string literal to 255 characters, including doubled quotes.
    fragments = [value[i:i+100] for i in range(0,len(value),100)] or ['']
    literal = '&'.join('"'+fragment.replace('"','""')+'"' for fragment in fragments)
    return f'EXACT({cell},{literal})'

def numeric_sum(refs):
    if not refs:return '0'
    if len(refs)>250:raise ValueError('too many rows for v0.6 Excel formula; split or implement range aggregate')
    args=','.join(refs)
    return f'IF(COUNT({args})={len(refs)},SUM({args}),"{UNKNOWN}")'

def write_caches(path, cache, names=SHEETS):
    # Patch only formula cached <v> values of the original openpyxl file, preserving styles and formulas.
    # Cache values come from the original validated computation or its explicitly checked derived quantities.
    fd,temp=tempfile.mkstemp(suffix='.xlsx',dir=path.parent);os.close(fd)
    try:
        with zipfile.ZipFile(path) as zin,zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                b=zin.read(item.filename)
                if item.filename.startswith('xl/worksheets/sheet') and item.filename.endswith('.xml') and '/' not in item.filename[len('xl/worksheets/'):]:
                    index=int(item.filename[len('xl/worksheets/sheet'):-4])-1
                    expected=cache[names[index]]
                    root=ET.fromstring(b);seen=set()
                    for c in root.iter('{'+NS+'}c'):
                        if c.find('{'+NS+'}f') is None:continue
                        address=c.attrib['r'];v=expected[address];seen.add(address)
                        old=c.find('{'+NS+'}v')
                        if old is None:old=ET.SubElement(c,'{'+NS+'}v')
                        if isinstance(v,str):c.set('t','str');old.text=v
                        else:c.set('t','n');old.text=str(v)
                    if seen!=set(expected):raise ValueError('formula cache coverage mismatch')
                    b=ET.tostring(root,encoding='utf-8',xml_declaration=True)
                zout.writestr(item,b)
        os.replace(temp,path)
    finally:
        if os.path.exists(temp):os.unlink(temp)

class Export:
    def __init__(self, inp, result, run_id, mode=None):
        self.labor_only=inp.get('export_scope')=='labor'
        if result.get('engine_version')!=('0.3.0-test' if self.labor_only else '0.5.0-test') or (result.get('document_hash')!=PDF_HASH and not result.get('document_version')):
            raise ValueError('unsupported source snapshot')
        self.inp=inp;self.r=result;self.run_id=run_id
        self.mode=output_mode(mode) if mode is not None else None
        self.w=Workbook();self.w.remove(self.w.active)
        self.cache={s:{} for s in SHEETS}; self.editable=[];self.review=[];self.details=[]
        self.w.calculation=CalcProperties(calcMode='auto',fullCalcOnLoad=True,forceFullCalc=True)
        self.w.properties.creator='Local Estimate Pilot';self.w.properties.title='직접노무비 산출서' if self.labor_only else '직접공사비 산출서 (기술 검증용)'
        for s in SHEETS:
            if not self.labor_only or s not in (MAT,EXP):
                self.w.create_sheet(s)
    def set(self,s,coord,v,*,kind='text',fmt=None,comment=None):
        c=self.w[s][coord]
        c.value=v
        if isinstance(v,str) and kind!='formula':c.data_type='s' # text injection prevention
        color={'input':BLUE,'source':GREEN,'text':GRAY,'formula':'172431','warning':ORANGE}.get(kind,GRAY)
        c.font=Font(name='맑은 고딕',size=10,color=color)
        c.alignment=Alignment(vertical='center',horizontal='right' if isinstance(v,(int,float)) else 'left',wrap_text=True)
        if fmt:c.number_format=fmt;c.alignment=Alignment(vertical='center',horizontal='right')
        if kind=='input':
            c.fill=PatternFill('solid',fgColor='EDF6FF');c.protection=Protection(locked=False)
            self.editable.append((s,coord,v,comment or '입력값 변경 시 원천 근거 재검토'))
            # validation plus actual formula guards (paste can bypass validation)
            rule=DataValidation(type='decimal',operator='greaterThanOrEqual' if v==0 else 'greaterThan',formula1='0',allow_blank=False)
            rule.showErrorMessage=True;rule.errorTitle='수치 확인';rule.error='유효한 수치만 입력하세요.';self.w[s].add_data_validation(rule);rule.add(c)
        if comment:c.comment=Comment(str(comment),'산출 근거')
        return c
    def f(self,s,coord,formula,expected,fmt=QFMT):
        self.set(s,coord,formula,kind='formula',fmt=fmt)
        self.cache[s][coord]=val(expected)
    def row(self,s,r,values):
        for j,v in enumerate(values,1):
            if v is not None:self.set(s,f'{L(j)}{r}',v)
    def setup(self,s,title,widths,headers,note):
        ws=self.w[s]; n=len(widths); end=L(n)
        ws.sheet_view.showGridLines=False;ws.freeze_panes='C5'
        ws.sheet_properties.pageSetUpPr.fitToPage=True
        ws.page_setup.orientation='landscape';ws.page_setup.paperSize=ws.PAPERSIZE_A3 if n>10 else ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth=1;ws.page_setup.fitToHeight=0
        ws.print_title_rows='1:4';ws.sheet_properties.outlinePr.summaryRight=False
        ws.oddFooter.center.text='기술 검증용 · 공식 설계 승인 아님';ws.oddFooter.right.text='&P / &N'
        ws.page_margins.left=.25;ws.page_margins.right=.25;ws.page_margins.top=.38
        ws.page_margins.bottom = .65
        ws.page_margins.footer = .25
        for j,width in enumerate(widths,1):ws.column_dimensions[L(j)].width=width
        for r,txt,sz,col,fill in [(1,title,18,'FFFFFF',NAVY),(2,'■ 작업명 : '+str(self.inp.get('title','')),11,NAVY,LIGHT),(3,note,10,ORANGE,'FFF4E7')]:
            ws.merge_cells(f'A{r}:{end}{r}');c=self.set(s,f'A{r}',txt);c.font=Font(name='맑은 고딕',size=sz,bold=r!=3,color=col);c.fill=PatternFill('solid',fgColor=fill);c.alignment=Alignment(wrap_text=True,vertical='center');ws.row_dimensions[r].height={1:32,2:28,3:32}[r]
        for j,h in enumerate(headers,1):
            c=self.set(s,f'{L(j)}4',h);c.fill=PatternFill('solid',fgColor=NAVY);c.font=Font(name='맑은 고딕',bold=True,color='FFFFFF',size=10);c.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
        ws.row_dimensions[4].height=30
    def finish(self,s,total=None):
        ws=self.w[s]; end=ws.max_column; endrow=ws.max_row
        for row in ws.iter_rows(min_row=5,max_row=endrow,max_col=end):
            r=row[0].row;ws.row_dimensions[r].height=max(ws.row_dimensions[r].height or 30,30)
            for c in row:
                if c.value is None:continue
                if r==total:
                    c.fill=PatternFill('solid',fgColor=LIGHT);c.font=Font(name='맑은 고딕',size=11,bold=True,color=NAVY)
                    c.border=Border(top=Side(style='medium',color=NAVY))
                elif c.fill.patternType is None and r%2==0:c.fill=PatternFill('solid',fgColor='F6F8FA')
                if r!=total:c.border=Border(bottom=Side(style='hair',color='DCE4EA'))
        ws.print_area=f'A1:{L(end)}{endrow}'
        # Guard against accidental formula edits; no password, user can intentionally unprotect.
        ws.protection.sheet=self.mode!=EDITABLE;ws.protection.selectLockedCells=False;ws.protection.selectUnlockedCells=False
        ws.protection.formatColumns=False;ws.protection.formatRows=False
    def add_review(self,kind,item,detail,source=''):
        detail,source=str(detail),str(source)
        if self.mode and (SHA256_TEXT.search(detail) or SHA256_TEXT.search(source)):
            self.details.append((kind,str(item),detail,source))
            detail=SHA256_TEXT.sub('〔상세 참조〕',detail)
            source=SHA256_TEXT.sub('〔상세 참조〕',source)
        self.review.append((kind,str(item),detail,source))

    def review_conditions(self,it,qr):
        n=it['item'];answers=it['answers']
        raw=json.dumps(answers,ensure_ascii=False)
        rule=qr.get('record_id') or '미확정'
        if not self.mode:
            self.add_review('작업조건',n,raw,rule)
            for item in qr.get('rule_provenance',[]):self.add_review('등록 규칙',n,item)
            return
        labels={**CONDITION_LABELS,**{q['key']:q['label'] for q in qr.get('question_schema',[]) if q.get('label')}}
        for key,label in labels.items():
            if key in answers:
                self.add_review('작업조건',n,f'{label} — {readable_answer(answers[key])}')
        self.details.append(('작업조건 원본',str(n),raw,str(rule)))
        self.details.extend(('등록 규칙',str(n),item,'') for item in qr.get('rule_provenance',[]))
    def quantities(self):
        self.setup(QTY,'물 량 산 출 서',[9,12,34,14,12,18,44,27],['순번','구분','작업명 / 자재명','단계 / 품번호','단위','입력물량','산출근거 / 규격','비고'],'파란색 입력물량 수정 가능. 작업물량과 자재 소요량은 별도 입력이며 관계가 검증된 경우에만 연동한다.')
        self.setup(QSUM,'물 량 집 계 표',[10,37,18,12,19,35],['품 번호','품내역','작업 구분','단위','집계수량','적용 기준'],'물량산출의 작업별·단계별 수량을 참조. 설치·해체 면적을 중복 합산하지 않는다.')
        qmap={};allocmap={};r=5;sr=5;dimrefs=self.dimension_sheet()
        for it in self.r['items']:
            n=it['item'];qr=it['quantity_result'];phases={}
            for rr in qr['resources']:
                k=rr['phase'];q=rr['quantity'];unit=rr.get('quantity_unit') or ('㎡' if 'daily_output' in rr else 'm')  # registered rules carry their unit
                if k in phases and phases[k]!=(q,unit):raise ValueError('resource phase quantity mismatch')
                phases[k]=(q,unit)
            if not phases:
                a=it['answers']
                for k,field,unit in ([('install','install_m2','㎡'),('remove','remove_m2','㎡')] if qr['code'] in ('2-7-2','2-7-3') else [('remove','quantity_m','m')] if qr['code']=='4-1-4' else []):
                    try:
                        if field in a and D(str(a[field])).is_finite() and D(str(a[field]))>0:phases[k]=(str(a[field]),unit)
                    except Exception:pass
            if not phases:
                a=it['answers'];q=None;unit=a.get('quantity_unit','미확정')
                try:
                    if D(str(a.get('quantity'))).is_finite() and D(str(a.get('quantity')))>0:q=str(a['quantity'])
                except Exception:pass
                phases={'unknown':(q,unit)}
            for ph,(q,unit) in phases.items():
                title=it['work_name'];label=PHASE.get(ph,'미검증 작업');standard=f"{qr['division'] or ''} {qr['code'] or '미확정'}"
                specification = ' · '.join(filter(None, (standard, qr.get('valve_spec'))))
                d=dimrefs.get(n)
                shift=work_conversion(d[2],unit) if d else None
                link=d is not None and q is not None and shift is not None and D(str(q))==shift_work_quantity(d[1],shift)
                if d and qr['resources'] and not link:
                    raise ValueError('저장된 치수 합계·단위와 적용 물량이 다릅니다. 품셈과 물량을 검토한 뒤 다시 출력하세요.')
                self.row(QTY,r,[n,'작업',title,label,unit,None,specification,'치수산출 시트 합계' if link else '직접 입력 기준'])
                if link:
                    rows=d[0][0]+':'+d[0][-1].split('!')[-1];total=f'SUM({rows})'
                    if shift:total += '*1000' if shift==3 else '/1000'
                    valid=f'AND(COUNT({rows})={len(d[0])},{total}>=1E-12,{total}<=1E12)'
                    self.f(QTY,f'F{r}',guarded(valid,total),num(q))
                elif q is not None:self.set(QTY,f'F{r}',num(q),kind='input',fmt=QFMT,comment='감독 입력 물량. 작업조건 고정; 규격·품셈 변경은 프로그램에서 재산정.')
                else:self.set(QTY,f'F{r}',UNKNOWN,kind='warning')
                self.row(QSUM,sr,[n,title,label,unit,None,specification]);qref=ref(QTY,f'F{r}')
                self.f(QSUM,f'E{sr}',guarded(pos(qref),qref),num(q));qmap[n,ph]=ref(QSUM,f'E{sr}');r+=1;sr+=1
            self.add_review('품셈',n,f"{qr['division']} {qr['code']} {qr['standard_title']} | PDF {qr['source_pdf_pages']}쪽",self.source_ref())
            original=it['answers']
            if qr['resources'] and original.get('quantity') and any((q,u)!=(original['quantity'],original.get('quantity_unit')) for q,u in phases.values()):
                self.add_review('기본 물량 기록',n,f"{original['quantity']} {original.get('quantity_unit','')} · {original.get('quantity_basis_note','')}",
                                '품셈에 사용한 작업 단계별 물량은 물량집계표에 표시합니다.')
            self.review_conditions(it,qr)
            if original.get('work_scope'):
                self.add_review('실제 작업 범위',n,original['work_scope'])
            if qr.get('duplicate_reference'):
                self.add_review('독립 작업 확인',n,qr['duplicate_reference'])
            for location in qr.get('duplicate_references', []):
                self.add_review('독립 작업 확인',n,location)
            if small:=qr.get('small_quantity'):
                self.add_review('소규모 작업량',n,small['choice']+' · '+small['basis'],
                                f"공통 1-2-9 PDF {small['pdf_page']}쪽 | {small['document_hash']}")
                if mixed:=small.get('mixed_review'):
                    rows=' · '.join(f"품 {r['item']} {r['height']}m: {r['actual']}㎡ ÷ {r['daily']}㎡/일 = {r['days']}일" for r in mixed['rows'])
                    self.add_review('규격 혼재 [주]③㉰',n,rows+f" · 합계 {mixed['days']}일",
                                    f"감독자 {mixed['reviewer']} · {mixed['basis']} · 공통 1-2-9 PDF 75쪽 · 2-7-1 PDF 103쪽")
            for blocker in qr['blockers']:
                self.add_review('품 검토 필요',n,blocker)
            for ph,g in (qr.get('general_conditions') or {}).get('phases',{}).items():  # TASK-004B
                facts = (' · 실제 조건 ' + (', '.join(g['site_facts']) or '없음')) if 'site_facts' in g else ''
                decisions = []
                for e in g['entries']:
                    description = [e.get('reason'), e.get('scope') and '범위 '+e['scope'],
                                   e.get('rate_difference_reason') and '검토율 차이 '+e['rate_difference_reason'],
                                   e.get('adjustment_reason') and '조정 '+e['adjustment_reason']]
                    if e.get('excluded_conditions'):
                        description.append('미적용 환경 '+', '.join(e['excluded_conditions'])+' · '+e['exclusion_reason'])
                    rate = e['percent']+'%' if e['applies']=='yes' else '해당 없음'
                    decisions.append(f"{LABELS[e['kind']]} {rate}"+''.join(f" ({x})" for x in description if x))
                    for condition in [*(e.get('conditions') or []), *(e.get('excluded_conditions') or [])]:
                        review=(e.get('condition_reviews') or {}).get(condition)
                        if not review:
                            continue
                        decision={'apply':'적용 검토','exclude':'미적용'}[review['decision']]
                        rate=f" · 개별 검토율 {review['percent']}%" if review['decision']=='apply' else ''
                        overlap={'combined':'환경 종합·동일 영향','independent':'환경 종합·별개 영향',
                                 'included':'개별 품셈 포함','none':'별도 할증 대상 아님'}[review['overlap']]
                        self.add_review('환경별 검토',n,
                                        f"{PHASE.get(ph,ph)} · {condition} · {decision}{rate} · {overlap} · {review['scope']} · {review['basis']}",
                                        f"{e['source']} | 검토자 {g['reviewer']}")
                self.add_review('일반 할증',n,f"{PHASE.get(ph,ph)} 합계 {g['percent']}%{facts} · {qr['general_conditions']['formula']} | "+' / '.join(decisions),
                                f"{qr['general_conditions']['basis']} | 검토자 {g['reviewer']}")
            if 'work_scope_review' in qr:
                for row in qr['work_scope_review']:
                    choice = f" · 선택/검토: {row['selection']}" if row['selection'] else ''
                    self.add_review(row['kind'],n,row['text']+choice,f"PDF {row['page']}쪽 · {row['source']}")
                if self.labor_only and qr.get('record_id') and not qr['work_scope_review']:
                    self.add_review('작업 범위',n,'등록 규칙에 포함·제외·별도 작업으로 확인된 원문 근거가 없습니다.')
            else:
                for x in qr['includes']:self.add_review('포함작업',n,x)
                for x in qr['separate_review']:self.add_review('별도 검토',n,x)
            if self.labor_only:
                for rule in qr.get('pending_cost_rules',[]):
                    self.add_review('별도 비용 · 미산정',n,rule.get('evidence') or rule.get('name') or rule['kind'],
                                    rule.get('note_id',''))
            for m in qr.get('material_quantities',[]):self.add_review('자재 정미수량',n,f"{m['name']} {m['quantity']} (원문 {m['cell']} · 정미, 할증·구매단위 전)",'구매 자재는 재료비 단계에서 별도 입력')
        for line in self.r['material_rows']:
            refs=[]
            for a in line['allocations']:
                self.row(QTY,r,[a['item'],'자재',line['name'],line['id'],a['unit'],None,a['basis'],line['spec']]);self.set(QTY,f'F{r}',num(a['quantity']),kind='input',fmt=QFMT,comment='별도 자재 소요량. 작업물량 변경 시 관련 자재량도 검토/수정해야 함.')
                refs.append(ref(QTY,f'F{r}'));r+=1
            allocmap[line['id']]=refs
        self.finish(QTY);self.finish(QSUM);return qmap,allocmap
    def dimension_sheet(self):
        """Rows entered as dimensions, with input cells and a row formula each. Returns {item: (row refs, quantity, unit)}."""
        items=[(it['item'],it['answers']['quantity_rows']) for it in self.r['items'] if isinstance(it['answers'].get('quantity_rows'),dict)]
        if not items:return {}
        self.w.create_sheet(DIMS);self.cache[DIMS]={}
        self.setup(DIMS,'치 수 산 출',[8,6,24,18,8,12,12,12,11,13,9,9,15,7,44],['품 번호','행','산출 유형','행 이름','치수 단위','길이·가로','세로·하단 높이','상단 높이·외경(mm)','두께(mm)','단위중량','개수','m 환산','행 물량','단위','산출식 / 근거'],
                   '행 물량이 미확정이면 치수·정수 개수·단위·선택한 높이 구간을 확인하세요. 단위와 품셈 변경은 프로그램에서 다시 검토하세요.')
        out={};r=5
        pinned={it['item'] for it in self.r['items'] if any('[주]⑨' in str(x.get('derivation','')) for x in it['quantity_result'].get('resources',[]))}
        for n,d in items:
            refs=[]
            for k,row in enumerate(d['rows'],1):
                kind=d['kind'];c=f'L{r}';div='/1000' if d['unit']=='t' else ''
                self.row(DIMS,r,[n,k,kind,row['label'] or '-',row['dim_unit'],None,None,None,None,None,None,None,None,d['unit'],d['formula']])
                cells=[]
                def put(col,v,label):
                    self.set(DIMS,f'{col}{r}',num(v),kind='input',fmt=QFMT,comment=f'품 {n} {k}행 {label} (입력값, 원본 단위 {row["dim_unit"]})');cells.append(f'{col}{r}')
                for key,col in DIMCOLS[kind].items():put(col,row['entered'][key],key)
                put('K',row['entered']['count'],'개수')
                self.set(DIMS,c,1 if row['dim_unit']=='m' else 0.001,kind='source',fmt=QFMT)
                if kind=='length':expr=f'F{r}*{c}*K{r}'
                elif kind=='area':expr=f'F{r}*{c}*G{r}*{c}*K{r}'
                elif kind=='scaffold':expr=f'F{r}*{c}*(H{r}-G{r})*{c}*K{r}';cells.remove(f'G{r}')
                elif kind=='plate_weight':
                    put('I',row['thickness_mm'],'두께(mm)');self.set(DIMS,f'J{r}',num(row['density_kg_m3']),kind='source',fmt=QFMT,comment=f"{row['material']} 단위중량 kg/㎥: 공통부문 재료의 단위 중량 표 PDF 67쪽")
                    expr=f'F{r}*{c}*G{r}*{c}*I{r}/1000*J{r}*K{r}{div}'
                elif kind=='grating_weight':
                    self.set(DIMS,f'J{r}',num(row['unit_weight_kg_m2']),kind='input',fmt=QFMT,comment='그레이팅 ㎡당 중량(kg/㎡) 근거: '+row['unit_weight_source']);cells.append(f'J{r}')
                    expr=f'F{r}*{c}*G{r}*{c}*J{r}*K{r}{div}'
                else:
                    put('H',row['outer_diameter_mm'],'배관 외경(mm), 근거 '+row['outer_diameter_source']);put('I',row['thickness_mm'],'보온 두께(mm)')
                    expr=f'PI()/4*((H{r}/1000+2*I{r}/1000)^2-(H{r}/1000)^2)*F{r}*{c}*K{r}'
                checks=[pos(*cells), f'K{r}=INT(K{r})', f'MAX({",".join(cells)})<=1000000000', f'MIN({",".join(cells)})>=1E-12',
                        f'EXACT(E{r},"{row["dim_unit"]}")', f'EXACT(N{r},"{d["unit"]}")',
                        f'{c}={1 if row["dim_unit"]=="m" else 0.001}']
                if kind=='scaffold':
                    # Older immutable snapshots did not record the selected band. Keep their heights fixed.
                    checks.extend([f'ISNUMBER(G{r})', f'G{r}={num(row["entered"]["bottom"])}', f'H{r}>G{r}'])
                    band=d.get('height_band_m')
                    if band:
                        checks.extend([f'H{r}*{c}>{num(band[0])}',f'H{r}*{c}<={num(band[1])}'])
                    else:
                        checks.append(f'H{r}={num(row["entered"]["top"])}')
                if n in pinned:  # TASK-011D: 13-3-1 [주]⑨ — X and the 구경 (OD) were reviewed in the program; other values make the row 미확정
                    checks.extend([f'I{r}={num(row["thickness_mm"])}', f'H{r}={num(row["outer_diameter_mm"])}'])
                cond='AND('+','.join(checks)+')'
                self.f(DIMS,f'M{r}',guarded(cond,expr),num(row['quantity']));refs.append(ref(DIMS,f'M{r}'));r+=1
            out[n]=(refs,d['quantity'],d['unit'])
            self.add_review('물량산출',n,f"{d['formula']} | {len(d['rows'])}행 합계 {d['quantity']} {d['unit']} (품셈 적용 물량, 구매 물량 아님)",'; '.join(d['sources']) or '감독 입력 치수')
        self.finish(DIMS);return out
    def labor(self,qmap):
        self.setup(WAGE,'노 임 단 가 및 직 종 별 노 무 비',[11,22,15,20,20,20,32,45],['직종번호','직종','기준시간','노임(원/일)','집계공량(인·일)','노무비(원)','적용일 / 상태','원천 근거'],'등록 노임 버전 고정. 파란색 단가를 수정하면 기존 출처와 달라지므로 검토근거의 변경 내역을 확인한다.')
        self.setup(LAB,'공 량 산 출 내 역 서',[9,16,16,23,13,17,16,17,18,18,19,34],['품 번호','품셈','구분','직종 / 장비','단위','적용물량','기준공량 / 작업조','기준수량 / 일당시공량','산출공량','적용공량','노무비 기초(원)','원문 근거'],'공량 소수 넷째 자리 반올림(인력), 장비량은 미반올림 계산. 직종별 합산 후 원 미만 절사. 품셈과 조건 변경은 프로그램에서.')
        wmap={}; role_refs=defaultdict(list); item_cost=defaultdict(list);eqrefs=defaultdict(list)
        self.item_labor=defaultdict(list)
        previous_row={}; running_krw=defaultdict(D)
        if self.labor_only:
            for col,label,width in (('M','실제 물량',16),('N','품별 배분 노무비(원)',18),('O','직종 누계 기초',16),
                                    ('P','일반 할증 전 공량',18)):
                self.w[LAB].column_dimensions[col].width=width
                self.set(LAB,f'{col}4',label)
            self.w[LAB].column_dimensions['O'].hidden=True
        for r,role in enumerate(self.r['labor_by_role'],5):
            wr=role.get('wage') or {};wmap[norm_role(role['role'])]=r
            source=self.r.get('wage_source') or {};src=source.get('source_url','')
            self.row(WAGE,r,[wr.get('code','미확정'),role['role'],wr.get('hours_per_day'),None,None,None,source.get('effective_date','미확정'),wr.get('evidence') or role.get('unresolved_reason')])
            if role['amount_krw'] is not None:self.set(WAGE,f'D{r}',wr['krw_per_day'],kind='input',fmt=MONEY,comment=f"{source.get('title','')} | {wr.get('evidence','')} | {src} | 양의 정수 원/일만 허용")
            else:self.set(WAGE,f'D{r}',UNKNOWN,kind='warning')
            self.add_review('노임단가',role['role'],f"{wr.get('evidence','미확정')} | {source.get('effective_date','')} | {source.get('review_status','')}",src)
            if role.get('role_mapping'):  # TASK-010G: the supervisor's link from a source role without a published wage
                m=role['role_mapping'];self.add_review('직종 수동 연결',role['role'],(f"원문 직종 → {m['applied_role']}({m['applied_code']})" if m.get('applied_role') else f"별도 노임 {m['krw_per_day']}원/일")+' | 근거: '+m['basis'],'감독자 수동 연결')
            if wr.get('flag')=='limited_sample' and role['amount_krw'] is not None:self.add_review('표본 부족 노임',role['role'],'조사현장 5개 미만 표시 노임을 감독자가 확인하고 적용',src)
        r=5
        for it in self.r['items']:
            n=it['item'];qr=it['quantity_result'];labrows={(x['phase'],x['role']):x for x in self.r['labor_rows'] if x['item']==n}
            for res in qr['resources']:
                ph=res['phase'];q=qmap[n,ph];is_labor=res['kind']=='labor';wrow=wmap.get(norm_role(res['name']));a=labrows.get((ph,res['name']))
                if self.labor_only and not is_labor:
                    self.add_review('장비 공량 · 비용 미산정',n,f"{res['name']} {res['amount']} {res['unit']}",'직접노무비 출력 범위 외')
                    continue
                basis=res.get('daily_output',res.get('base_quantity'));factor=res['factor'];page=','.join(map(str,qr['source_pdf_pages']))
                self.row(LAB,r,[n,f"{qr['division']} {qr['code']}",PHASE.get(ph,ph),res['name'],res['unit'],None,None,None,None,None,None,f"PDF {page}쪽 | 표 위치 {res['source_cell']}"+(f" | {res['derivation']}" if res.get('derivation') else '')])
                small=res.get('small_quantity')
                predicate, used, expected=pos(q),q,res['quantity']
                if small:
                    expected=small['applied']
                    b=small['base']
                    if small['raise_minimum']:
                        used=f'IF({q}>={b},{q},IF({q}<={b}/2,{b}/2,{b}))'
                    else:
                        predicate=f'AND({predicate},{q}={small["actual"]})'
                elif 'daily_output' in res:
                    b=max(D(res['daily_output']),D(res.get('base_daily_output',res['daily_output'])))
                    predicate=f'AND({predicate},{q}>={b:f})'
                self.f(LAB,f'F{r}',guarded(predicate,used),num(expected))
                if self.labor_only:
                    self.f(LAB,f'M{r}',guarded(pos(q),q),num(res['quantity']))
                    f0=res.get('before_general_factor',factor)
                    self.f(LAB,f'P{r}',guarded(pos(f'F{r}',f'H{r}'),f'F{r}*{f0}/H{r}'),num(res.get('before_general_amount',res['amount'])))
                self.set(LAB,f'G{r}',num(factor),kind='source',fmt=QFMT);self.set(LAB,f'H{r}',num(basis),kind='source',fmt=QFMT)
                self.f(LAB,f'I{r}',guarded(pos(f'F{r}',f'G{r}',f'H{r}'),f'F{r}*G{r}/H{r}'),num(res['amount']))
                if is_labor:
                    self.f(LAB,f'J{r}',guarded(f'AND({pos(f"I{r}")},ROUND(I{r},4)>0)',f'ROUND(I{r},4)'),num(a['applied_days']) if D(a['applied_days'])>0 else None)
                    role_refs[norm_role(res['name'])].append(ref(LAB,f'J{r}'))
                    wr=ref(WAGE,f'D{wrow}');wage=self.r['labor_by_role'][wrow-5];raw=None
                    if wage['amount_krw'] is not None and D(a['applied_days'])>0:raw=num(D(a['applied_days'])*D(wage['wage']['krw_per_day']))
                    self.f(LAB,f'K{r}',guarded(f'AND({pos(f"J{r}",wr)},{wr}=INT({wr}))',f'J{r}*{wr}'),raw,QFMT);item_cost[n].append(ref(LAB,f'K{r}'));item_cost[n,ph].append(ref(LAB,f'K{r}'))
                    if self.labor_only:
                        role=norm_role(res['name'])
                        prior=previous_row.get(role)
                        prior_value=running_krw[role]
                        current=prior_value+D(a['applied_days'])*D(wage['wage']['krw_per_day']) if raw is not None else None
                        prior_ref=f'O{prior}' if prior else '0'
                        self.f(LAB,f'O{r}',guarded(f'AND(ISNUMBER(K{r}),ISNUMBER({prior_ref}))',f'ROUND({prior_ref}+K{r},4)'),num(current))
                        self.f(LAB,f'N{r}',guarded(f'ISNUMBER(O{r})',f'INT(O{r})-INT({prior_ref})'),
                               int(current)-int(prior_value) if current is not None else None,MONEY)
                        previous_row[role]=r
                        if current is not None:running_krw[role]=current
                        self.item_labor[n].append(ref(LAB,f'N{r}'))
                else:
                    self.f(LAB,f'J{r}',guarded(pos(f'I{r}'),f'I{r}'),num(res['amount']));eqrefs[n].append(ref(LAB,f'J{r}'))
                    self.set(LAB,f'K{r}','경비 반영')
                r+=1
        wage_amounts=[]
        for i,role in enumerate(self.r['labor_by_role'],5):
            refs=role_refs[norm_role(role['role'])]; valid=all(self.cache[LAB][x.split('!')[-1]]!=UNKNOWN for x in refs)
            self.f(WAGE,f'E{i}','=IFERROR('+numeric_sum(refs)+',"미확정")',num(role['days']) if valid else None)
            amount=f'INT(ROUND(D{i}*E{i},4))' if self.labor_only else f'INT(D{i}*E{i})'
            self.f(WAGE,f'F{i}',guarded(f'AND({pos(f"D{i}",f"E{i}")},D{i}=INT(D{i}))',amount),role['amount_krw'] if valid else None,MONEY);wage_amounts.append(f'F{i}')
        total=max(5,5+len(wage_amounts));self.row(WAGE,total,['','직접노무비 계'])
        standard_labor=self.r.get('standard_labor_krw',self.r['direct_labor_krw'])
        self.f(WAGE,f'F{total}','=IFERROR('+ (numeric_sum(wage_amounts) if standard_labor is not None else '"미확정"')+',"미확정")',standard_labor,MONEY)
        if r==5:self.row(LAB,5,['','','','공량 미확정'])
        self.finish(LAB);self.finish(WAGE,total);return ref(WAGE,f'F{total}'),item_cost,eqrefs
    def source_ref(self):
        """TASK-011D: the 2026 notice URL only for that document; a registered revision shows its own record and never an invented URL."""
        if self.r['document_hash']==PDF_HASH:return 'https://cost.kict.re.kr/#/notice/file/detail/44862'
        s=self.r.get('document_source') or {}
        return ' · '.join(x for x in (s.get('publisher'),s.get('title') or self.r.get('document_version'),s.get('version'),'SHA-256 '+self.r['document_hash']) if x)+' (등록 출처 URL 없음)'
    def expenses(self,item_cost,eqrefs):
        self.setup(EXP,'경 비 산 출 내 역 서',[9,28,18,16,18,18,18,16,20,42],['품 번호','경비명','계산 유형','단위','수량 / 노무비','단가 / 요율','일일료(원)','사용일수','금액(원)','출처 / 비고'],'품셈 공구손료는 해당 품의 노무비 기초에만 적용. 별도 임대·운반 등은 독립 입력. 단가 및 별도 계상 근거 검토 필요.')
        amounts=[]
        for r,e in enumerate(self.r['expense_rows'],5):
            b=e['basis'];n=e['item'];kind=e['kind'];src=e.get('source','')
            ownership_label={'official':'공식 자료','manual':'별도 수기 근거','test':'시험용 합성 자료'}.get(b.get('data_kind'),'확인 필요')
            self.row(EXP,r,[n,e['name'],{'standard_labor_percentage':'인력품 비율','standard_equipment':'장비 대·일','rental':'임대','unit_price':'단위당','fixed_quote':'정액','standard_no_charge':'별도계상 없음(확인)','general_tool_percentage':'인력품 비율(공통 1-2-6)','equipment_rental':f"장비 임대 {b.get('rate_unit','')} · {b.get('equipment_spec','')}",
                'machine_ownership':f"장비 손료({ownership_label}) 원/대·시간 · {b.get('equipment_spec','')}"}.get(kind,kind),b.get('quantity_unit','원'),None,None,None,None,None,src])
            def inputcol(col,v,fmt=QFMT): self.set(EXP,f'{col}{r}',num(v),kind='input',fmt=fmt,comment=src)
            def constant(col,v,fmt=QFMT): self.set(EXP,f'{col}{r}',num(v),kind='source',fmt=fmt)
            a,bref,c,d=[f'{col}{r}' for col in 'EFGH']
            if kind in ('standard_labor_percentage','general_tool_percentage'):
                refs=[x for ph in b['phases'] for x in item_cost[n,ph]] if b.get('phases') else item_cost[n]
                self.f(EXP,a,'=IFERROR('+numeric_sum(refs)+',"미확정")',num(b['labor_base_krw']),QFMT);constant('F',b['rate'],RATE);formula=guarded(pos(a,bref),f'INT({a}*{bref})')
            elif kind=='standard_equipment':
                self.f(EXP,a,'=IFERROR('+numeric_sum(eqrefs[n])+',"미확정")',num(b['quantity']))
                if e['price_status']=='no_charge':constant('F',0,MONEY);formula=guarded(pos(a),'0')
                else:inputcol('F',b['krw_per_day'],PRICEFMT);formula=guarded(f'AND({pos(a,bref)},{a}*{bref}>=1)',f'INT({a}*{bref})')
            elif kind=='rental':
                inputcol('E',b['quantity']);inputcol('F',b['base_krw_per_unit'],PRICEFMT);inputcol('G',b['daily_krw_per_unit'],PRICEFMT);inputcol('H',b['days']);expr=f'{a}*({bref}+{c}*{d})';formula=guarded(f'AND({pos(a,d)},{pos(bref,c,zero=True)},{expr}>=1)',f'INT({expr})')
            elif kind=='unit_price':
                inputcol('E',b['quantity']);inputcol('F',b['krw_per_unit'],PRICEFMT);formula=guarded(f'AND({pos(a,bref)},{a}*{bref}>=1)',f'INT({a}*{bref})')
            elif kind=='fixed_quote':
                inputcol('F',b['amount_krw'],PRICEFMT);formula=guarded(f'AND({pos(bref)},{bref}>=1)',f'INT({bref})')
            elif kind=='equipment_rental':  # machines (E) x rate per machine-usage (F) x usage in hours/days/months (H)
                inputcol('E',b['quantity']);inputcol('F',b['krw_per_usage'],PRICEFMT);inputcol('H',b['usage']);expr=f'{a}*{bref}*{d}'
                formula=guarded(f'AND({pos(a,bref,d)},{expr}>=1)',f'INT({expr})')
                self.add_review('장비 임대',n,f"{b['equipment_spec']} · 사용 단위 {b['usage_unit']} · 포함: "+', '.join(f"{label} {'포함' if b['includes'][k] else '미포함(' + b['excluded_cost_reviews'][k] + ')'}" for k,label in (('operator','운전원'),('fuel','연료'),('transport','운반'))),src)
            elif kind=='machine_ownership':  # TASK-011C P2: machines (E) x hours (H) x hourly 손료 (F) = INT(acquisition (G) x coefficient sum x 10^exp), 8-1-5 ⑫
                if b.get('equipment_profile'):
                    p=b['equipment_profile']
                    self.add_review('승인 장비 프로필',n,f"{p['key']} · 개정 {p['revision']}",p['sha256'])
                setting=constant if 'managed_hours' in b else inputcol
                setting('E',b['quantity']);setting('G',b['acquisition_krw'],PRICEFMT);setting('H',b['hours'])
                self.f(EXP,bref,guarded(pos(c),f"INT({c}*{b['coefficient_int']}/10^{b['divisor_exponent']})"),num(b['krw_per_hour']),PRICEFMT)
                expr=f'{a}*{bref}*{d}'
                if 'managed_hours' in b:
                    m=num(b['managed_hours']); h=f"INT({c}*{b['wear_int']}/10^{b['wear_divisor_exponent']})"
                    expr=f'{a}*({m}*{bref}+({d}-{m})*{h})'
                    op=b['operating']
                    if op['mode']=='calculated':
                        expr+=f"+({a}*{d}*{num(op['litres_per_hour'])}*{num(op['fuel_krw_per_litre'])}*(1+{num(op['misc_percent'])}/100))"
                        expr+=f"+({a}*{num(op['operator_count'])}*{num(op['operator_hours'])}*{op['operator_daily_wage']}/{op['wage_hours']})+{num(op['other_operation_krw'])}+{num(op['transport_krw'])}"
                        self.add_review('운전경비·수송비',n,f"{op['fuel_type']} {op['litres_per_hour']} L/h · {op['fuel_krw_per_litre']}원/L · {op['fuel_date']} · 잡재료 {op['misc_percent']}% ({op['misc_basis']}) · {op['operator_role']} {op['operator_count']}인 × {op['operator_hours']}시간 · {op['operator_daily_wage']}원/{op['wage_hours']}시간 · 기타 {op['other_operation_krw']}원 ({op['other_operation_review']}) · 수송 {op['transport_krw']}원 ({op['transport_review']})",op['fuel_source'])
                    self.add_review('손료 시간',n,f"실제 {b['hours']}시간 · 관리비 {b['managed_hours']}시간 · 일별 {b['daily_hours']} · 보정 {b['harsh_percent']}% {b['harsh_basis'] or ''}",b['source_rule'])
                    formula=guarded(f'AND({pos(a,d)},{pos(bref,zero=True)},{expr}>=1)',f'INT({expr})')
                else:formula=guarded(f'AND({pos(a,bref,d)},{expr}>=1)',f'INT({expr})')
                test=b['data_kind']=='test'
                self.add_review('장비 손료',n,('[시험용 합성 자료 · 실제 설계 사용 금지] ' if test else '')
                                +f"{b['equipment_spec']} · G 취득가격(부가세 제외) 입력 {b['acquisition_value']}{b['acquisition_unit']} = {b['acquisition_krw']}원 · 시간당 손료계수 상각비 {b['depreciation_coefficient']} + 정비비 {b['maintenance_coefficient']} + 관리비 {b['management_coefficient']} (×10^{b['coefficient_exponent']}) · "
                                +f"운전경비: {b['excluded_cost_reviews']['operating']} · 수송비: {b['excluded_cost_reviews']['transport']} · {b['source_rule']}",src)
            elif kind=='standard_no_charge':
                constant('F',0,MONEY);formula=guarded(f'ISNUMBER({bref})','0')
            else:raise ValueError('unsupported expense kind')
            self.f(EXP,f'I{r}',formula,e['amount_krw'],MONEY);amounts.append(f'I{r}');self.add_review('경비',n,f"{e['name']} | {e.get('source_date','품셈 기준')} | {e.get('inclusions','')} | {e.get('spec','')} | {e.get('no_charge_reason') or ''}",src)
        for d in self.r.get('general_tool_decisions',[]):  # TASK-010G: the 1-2-6 decision is recorded whether applied or not
            self.add_review('공구손료 1-2-6',d['item'],('적용 '+d['rate_percent']+'% · 근거: '+d['basis']) if d['status']=='applied' else '미적용 · 사유: '+d['reason'],d['source'])
        standard_expense=self.r.get('standard_expense_krw',self.r['direct_expense_krw'])
        if not amounts:self.row(EXP,5,['','별도 경비 없음(확인)' if standard_expense==0 else '경비 검토 필요'])
        total=5+max(1,len(amounts));self.row(EXP,total,['','직접경비 계'])
        formula=numeric_sum(amounts) if standard_expense is not None else '"미확정"'
        # If a formerly valid work quantity or wage is removed, no-expense states still require review via total gate.
        self.f(EXP,f'I{total}','=IFERROR('+formula+',"미확정")',standard_expense,MONEY);self.finish(EXP,total);return ref(EXP,f'I{total}')
    def materials(self,allocmap,item_cost=None):
        self.setup(MAT,'재 료 비 집 계 표',[8,22,21,18,10,17,12,14,16,16,14,17,19,23,18,37],['순번','자재명','재질','규격','단위','설계수량','할증률','구매단위','구매수량','단중(kg/단위)','공급방식','가격적용수량','적용단가(원)','가격단위','금액(원)','가격 출처 / 비고'],'동일 규격 물량 합산 → 할증 → 구매단위 올림. 지급자재는 근거 확인 후 0원. 가격 단위/규격/할증 변경은 앱에서 재검토.')
        amounts=[];by_id={};qrows=[]
        contract=self.r.get('final_cost') or {}
        review_values=contract.get('contract_amounts') and contract.get('total_krw') is not None
        review_scope=self.r.get('material_scope_policy')=='body-allocation-v1' and contract.get('total_krw') is not None
        for x in self.inp.get('material_review',{}).get('lines',[]):
            if isinstance(x,dict) and 'id' in x:by_id.setdefault(x['id'],x)
        for r,m in enumerate(self.r['material_rows'],5):
            refs=allocmap[m['id']];orig=by_id[m['id']];mode=m['supply'];price=m.get('selected_price') or {};source=m.get('price_source') or m.get('supply_source') or m.get('blocker','')
            supply_label=({'provided':'발주처 지급','reused':'기존 자재 재사용','purchase':'시공업체 구매'}.get(mode,mode)
                          if self.r.get('material_supply_policy') else '지급' if mode=='provided' else '구매')
            self.row(MAT,r,[r-4,m['name'],m['material'],m['spec'],m['unit'],None,None,None,None,None,supply_label,None,None,m.get('price_unit','—'),None,source])
            self.f(MAT,f'F{r}',guarded(pos(*refs),f'SUM({",".join(refs)})'),num(m['input_quantity']))
            self.set(MAT,f'G{r}',num(m['loss_rule']['rate']),kind='source',fmt=RATE,comment=json.dumps(m['loss_rule'],ensure_ascii=False))
            step=m['purchase_increment'];expr=f'F{r}*(1+G{r})'
            if step is not None:
                self.set(MAT,f'H{r}',num(step),kind='source',fmt=QFMT);expr=f'ROUNDUP(({expr})/H{r},0)*H{r}'
            else:self.set(MAT,f'H{r}','실수량')
            self.f(MAT,f'I{r}',guarded(pos(f'F{r}'),expr),num(m['procurement_quantity']))
            if mode in ('provided','reused'):
                self.f(MAT,f'L{r}',guarded(pos(f'I{r}'),'0'),0);self.set(MAT,f'M{r}',0,kind='source',fmt=MONEY);formula=guarded(pos(f'I{r}'),'0')
                if self.r.get('material_supply_policy'):
                    self.add_review('자재 공급 방식',m['name'],f"{supply_label} · {m.get('supply_reason','')}",source)
                if mode=='provided' and review_values:
                    d=m['contract_value']
                    installer='도급자 설치 · 포함' if d['installer']=='contractor' else '별도 발주 설치 · 제외'
                    self.add_review('지급자재 계약 가액',m['name'],
                                    f"{m['spec']} · {m['input_quantity']} {m['unit']} · {installer} · 공급가액 {int(D(str(d['net']))):,}원 · VAT {int(D(str(d['vat']))):,}원",
                                    d['basis'])
            elif m['amount_krw'] is None:
                self.set(MAT,f'L{r}',UNKNOWN,kind='warning');self.set(MAT,f'M{r}',UNKNOWN,kind='warning');formula='="미확정"'
            else:
                basis=price['basis'];billing=f'I{r}'
                if basis=='pack':billing=f'I{r}/H{r}'
                elif basis=='mass':
                    if m['unit']=='kg':billing=f'I{r}'
                    elif m['unit']=='t':billing=f'I{r}*1000'
                    else:self.set(MAT,f'J{r}',num(orig['unit_mass_kg']),kind='source',fmt=QFMT,comment=orig.get('unit_mass_source'));billing=f'I{r}*J{r}'
                    if m['price_unit']=='원/t':billing=f'({billing})/1000'
                elif basis!='quantity':raise ValueError('unsupported material basis')
                self.f(MAT,f'L{r}',guarded(pos(f'I{r}'),billing),num(m['billing_quantity']));self.set(MAT,f'M{r}',num(m['krw_per_unit']),kind='input',fmt=PRICEFMT,comment=f"{source} | {m.get('price_source_date')} | {m.get('price_unit')} | {m.get('price_inclusions')}")
                expr=f'L{r}*M{r}';formula=guarded(f'AND({pos(f"L{r}",f"M{r}")},{expr}>=1)',f'INT({expr})')
            self.f(MAT,f'O{r}',formula,m['amount_krw'],MONEY);amounts.append(f'O{r}')
            if review_scope or mode=='provided' and review_values:
                checks=[]
                if review_scope:
                    checks.extend(displayed_text(f'{col}{r}',value) for col,value in
                                  (('K',supply_label),('D',m['spec']),('E',m['unit'])))
                if mode in ('provided','reused') or any(a.get('role')=='body' for a in m['allocations']):
                    checks.extend(f'{cell}={num(a["quantity"])}' for cell,a in zip(refs,m['allocations']))
                    checks.append(f'I{r}={num(m["procurement_quantity"])}')
                self.f(MAT,f'Q{r}',guarded(f'AND({",".join(checks)})','"확인"'),'확인',fmt=None);qrows.append(r)
            if review_scope:
                from material_engine import MATERIAL_ROLES
                for a in m['allocations']:
                    role=MATERIAL_ROLES.get(a.get('role'))
                    if role:
                        size=f" · 호칭 {m['nominal_mm']} mm" if m.get('nominal_mm') else ''
                        self.add_review('자재 적용 범위',m['name'],f"품 {a['item']} · {role}{size} · 정미 {a.get('net_quantity') or a['quantity']} {a['unit']}",a['basis'])
            loss=m['loss_rule']
            if self.mode:
                mode={'none':'할증 없음','included':'입력량에 포함','general':'공통 재료할증','specific':'개별 근거'}.get(loss['mode'],UNKNOWN)
                self.add_review('자재할증',m['name'],f"{mode} · {D(loss['rate'])*100:f}% · {loss['reason']}",loss.get('source','검토한 근거'))
                self.details.append(('자재할증 상세',m['name'],json.dumps(loss,ensure_ascii=False),m['id']))
            else:
                self.add_review('자재할증',m['id'],json.dumps(loss,ensure_ascii=False),'등록 표준품셈 또는 검토한 근거')
            self.add_review('자재 단가',m['id'],f"{m.get('price_source_date','')} | {m.get('price_unit','')} | {m.get('price_inclusions','')} | {m.get('supply_reason','')} | 선택 ID {m.get('selected_price_id','미확정')}",source)
        for r,m in enumerate(self.r.get('misc_material_rows',[]),5+len(self.r['material_rows'])):  # TASK-010G 잡재료비 = item labor x source rate
            self.row(MAT,r,[r-4,m['name'],'—',f"{m['item']}번 품 인력품",'식',None,None,None,None,None,'원문 요율',None,None,'인력품 × 요율',None,m['source']])
            self.f(MAT,f'F{r}','=IFERROR('+numeric_sum(item_cost[m['item']])+',"미확정")',num(m['labor_base_krw']),QFMT)
            self.set(MAT,f'G{r}',num(m['rate']),kind='source',fmt=RATE,comment=f"{m.get('rate_cell')} | {m['source']}")
            self.f(MAT,f'O{r}',guarded(f'AND({pos(f"F{r}",f"G{r}")},F{r}*G{r}>=1)',f'INT(F{r}*G{r})'),m['amount_krw'],MONEY);amounts.append(f'O{r}')
            self.add_review('잡재료비',m['item'],f"인력품 × {m['rate']} (재료비로 집계, 공구손료 경비와 구분)",m['source'])
        standard_material=self.r['material_cost_krw']
        if standard_material is not None:
            standard_material-=sum(q['components']['material'] for q in self.r.get('quote_rows',[]) if q['status']=='itemized')
        if not amounts:
            self.row(MAT,5,['','구매·지급 자재 없음(확인)' if standard_material==0 else '자재 검토 필요']);self.w[MAT].merge_cells('B5:D5')
        total=5+max(1,len(amounts));self.row(MAT,total,['','직접재료비 계'])
        summed=numeric_sum(amounts) if standard_material is not None else '"미확정"'
        if qrows:  # a row whose supply, spec or quantity was edited no longer counts as a confirmed material cost
            summed=f'IF(COUNTIF(Q{min(qrows)}:Q{max(qrows)},"확인")={len(qrows)},{summed},"미확정")'
        self.f(MAT,f'O{total}','=IFERROR('+summed+',"미확정")',standard_material,MONEY);self.finish(MAT,total)
        if review_values or review_scope:
            self.w[MAT].column_dimensions['Q'].hidden=True
            self.w[MAT].print_area=f'A1:P{total}'
        return ref(MAT,f'O{total}')
    def review_sheet(self):
        self.setup(REV,'검 토 사 항 및 산 출 근 거',[19,21,32,23,17,17,50] if self.mode else [16,17,32,25,20,20,56],['구분','대상','근거 / 입력 위치','원천 값 / 세부사항','현재 값','변경 상태','출처 / 검토 메모'],{'design':'[발주 전 설계용 · 공고·계약 정보 미확인] ','provisional':'[잠정 검토용 · 가정값·미확정 포함] '}.get((self.r.get('final_cost') or {}).get('stage'),'')+'미확정 상태는 앱에서 해결한 뒤 다시 출력. 파란 입력의 변경 내역은 자동 표시되지만 새 근거 검증을 대체하지 않는다.')
        application=self.inp.get('standard_application')
        version=self.r.get('document_version','2026 건설공사 표준품셈 정오표 1차 반영 | 최신성 미확인')
        if application:
            version=(f"{application['edition']} · {application['errata']} | 설계기준일 {application['design_date']} | "
                     f"적용 시작 {application['effective_from']} | 검증 범위 {application['verified_through']}까지")
        self.add_review('버전','PDF',version,self.r['document_hash']+
                        (f" | {application['notice']} | {application['notice_url']}" if application else ''))
        self.add_review('버전','노임단가',f"{self.r.get('wage_version_id')} | 기준일 {self.r['design_date']}",(self.r.get('wage_source') or {}).get('source_url',''))
        self.add_review('검증범위','노임단가',(self.r.get('wage_source') or {}).get('evidence_note','등록 단가 미확정'))
        self.add_review('버전','엔진',f"{ENGINE} | 원본 계산 {self.r['engine_version']} | 로컬 계산 실행 ID {self.run_id}",
                        f"초안 ID {self.inp['draft_id']}" if self.inp.get('draft_id') else '')
        for item in self.inp.get('excluded_items', []):
            detail=' · '.join(str(item[k]) for k in ('quantity','unit','rule') if item.get(k))
            self.add_review('산출 제외',item['name'],detail,item['reason'])
        for number,item in enumerate(self.inp['items'],1):
            if item.get('insulation_material'):
                self.add_review('보온재 사양',number,item['insulation_material'],'설계에서 기록한 현장 사양')
        for k,label in [('blockers','공량/노무 검토'),('missing_wages','노임 미확정'),('expense_blockers','경비 미확정'),('material_blockers','재료비 미확정'),('quote_blockers','직접견적 미확정')]:
            for v in self.r.get(k,[]):
                item=v.get('item',v.get('role','')) if isinstance(v,dict) else ''
                if self.mode and isinstance(v,dict):
                    self.add_review(label,item,v.get('reason','검토 필요'))
                    self.details.append((label,str(item),json.dumps(v,ensure_ascii=False),''))
                else:
                    self.add_review(label,item,json.dumps(v,ensure_ascii=False) if isinstance(v,dict) else v)
        for group in ('expense_review','material_review'):
            obj=self.inp.get(group,{})
            for n,v in (obj.get('items',{}) if group=='material_review' else obj).items():
                status=v.get('status',v.get('other_status','unknown'))
                reason=v.get('reason',v.get('review_reason',''))
                if self.mode:
                    label='별도 자재 공급 검토' if group=='material_review' else '별도 직접경비'
                    reason=reason if isinstance(reason,str) and reason.strip() else ''
                    state={'entered':'내역 있음'}.get(status,'확인 필요')
                    if status=='none':
                        state='없음 선택 · 확인됨' if v.get('none_confirmed') is True or reason else '없음 선택 · 확인 필요'
                    if group=='material_review' and status=='none' and v.get('supply_review')=='none' and v.get('none_confirmed') is True:
                        state='별도 구매 자재 없음 · 감독자 확인'
                        reason=reason or '품셈상 포함 및 별도 계상 재료비는 각각의 산출 근거 참조'
                    self.add_review(label,n,state,reason or '검토 사유 미작성')
                else:
                    self.add_review('검토 상태',n,reason,f"{group}: {status}")
        for m in self.r.get('material_rows',[]) if self.r.get('price_review_version') else []:
            if m.get('selected_price'):
                self.add_review('선택 단가',m['name'],f"{m['krw_per_unit']} {m['price_unit']} | {m['price_source_date']} | {m['price_inclusions']}",m['price_source'])
            for c in m.get('price_comparison',[]):
                difference=f"선택가 대비 차액 {c['applied_minus_this_krw']}원 ({c['applied_vs_this_percent']}%)" if c['comparable'] else c['reason']
                self.add_review('단가 비교',m['name'],f"{c.get('krw_per_unit')} {c.get('price_unit')} | {c.get('source_date')} | {difference}",c.get('source'))
        r=5
        for kind,item,detail,source in self.review:
            self.row(REV,r,[kind,item,None,None,None,None,source]);ws=self.w[REV];ws.merge_cells(start_row=r,start_column=3,end_row=r,end_column=6);self.set(REV,f'C{r}',detail);ws.row_dimensions[r].height=min(150,max(34,18*(len(detail)//72+1),18*(len(source)//45+1)));r+=1
        self.row(REV,r,['입력 변경 추적','','아래는 원본 DB 기준값과 현재 Excel 입력값 비교']);self.w[REV].row_dimensions[r].height=34;r+=1;changes=[]
        for s,coord,original,comment in self.editable:
            # Excel column widths use digit widths. Allow room for word wrapping and wide Hangul.
            memo_width = self.w[REV].column_dimensions['G'].width * 0.8
            lines = 0
            for line in comment.split('\n'):
                units = sum(2 if east_asian_width(ch) in ('W', 'F') else 1 for ch in line)
                lines += max(1, math.ceil(units / memo_width))
            self.w[REV].row_dimensions[r].height = min(409, max(30, 18 * lines + 6))
            self.row(REV,r,['입력',s,coord,None,None,None,comment]);self.set(REV,f'D{r}',original,kind='source',fmt=QFMT);rr=ref(s,coord)
            self.f(REV,f'E{r}',guarded(f'ISNUMBER({rr})',rr),original)
            self.f(REV,f'F{r}',f'=IFERROR(IF(AND(ISNUMBER(E{r}),E{r}=D{r}),"동일","변경"),"변경")','동일',None);changes.append(f'F{r}');r+=1
        if changes:
            start=changes[0];end=changes[-1];formula=f'=COUNTIF({start}:{end},"변경")'
        else:formula='=0'
        self.row(REV,r,['변경 건수']);self.f(REV,f'F{r}',formula,0,'0');total=r
        if self.details:
            r+=2
            self.row(REV,r,['검증 상세','','원본 조건·내부 식별자·SHA-256']);r+=1
            for kind,item,detail,source in self.details:
                self.row(REV,r,[kind,item,None,None,None,None,source])
                self.w[REV].merge_cells(start_row=r,start_column=3,end_row=r,end_column=6)
                self.set(REV,f'C{r}',detail)
                self.w[REV].row_dimensions[r].height=min(360,max(36,18*(len(detail)//55+1),18*(len(source)//44+1)))
                r+=1
        self.finish(REV,total)
        return ref(REV,f'F{total}')
    def quotes(self,components):
        """TASK-010G: direct-quote items on their own sheet; the summary adds them to the standard-based subtotals."""
        Q='직접견적';self.w.create_sheet(Q);self.cache[Q]={}
        self.setup(Q,'직 접 견 적 (표준품셈 없음)',[8,24,30,30,26,15,15,15,15,24],['품 번호','작업명','품셈 없음·적용 곤란 사유','견적 출처 / 작성일','작업 범위 · 수량','재료비(원)','노무비(원)','직접경비(원)','참고 금액(미집계)','검토'],'표준품셈 계산이 아닌 감독자 검토 견적. VAT·간접비 제외 금액만 직접비로 집계하며, 구성이 불명확한 일괄 견적은 참고 금액으로만 표시.')
        r=5
        itemized=[]
        for q in self.r.get('quote_rows',[]):
            self.row(Q,r,[q['item'],q['work_name'],q['no_standard_reason'],f"{q['source']} / {q['source_date']}",f"{q['scope']} · {q['quantity']} {q['unit']}",None,None,None,None,f"{'구분 확인' if q['status']=='itemized' else '구성 불명확 · 미집계'} · {q['reviewer']}"])
            if q['status']=='itemized':
                itemized.append(q)
                for col,k in zip('FGH',('material','labor','expense')):
                    reason=q.get('zero_reasons',{}).get(k)
                    self.set(Q,f'{col}{r}',q['components'][k],kind='input',fmt=MONEY,
                             comment=f"{q['source']} | 0원 사유: {reason}" if reason else q['source'])
            else:self.set(Q,f'I{r}',q['reference_krw'],kind='warning',fmt=MONEY,comment='직접비 집계에 넣지 않은 참고 금액')
            self.add_review('직접견적',q['item'],f"{q['no_standard_reason']} | {q['scope']} | VAT·간접비 제외 확인 | 중복 확인 | 감독자 {q['reviewer']}",q['source']);r+=1
        last=max(r-1,5);total=max(r,6);self.row(Q,total,['','직접견적 계'])
        combined=[]
        for col,k in zip('FGH',('material','labor','expense')):
            cells=f'{col}5:{col}{last}'
            formula=guarded(f'AND(COUNT({cells})={len(itemized)},MIN({cells})>=0)',f'SUM({cells})')
            self.f(Q,f'{col}{total}',formula,sum(q['components'][k] for q in itemized),MONEY)
        keys=('material_cost_krw','direct_labor_krw','direct_expense_krw')
        for i,((col,label),target,k) in enumerate(zip((('F','재료비'),('G','노무비'),('H','직접경비')),components,keys)):
            rr=total+2+i;self.row(Q,rr,['',f'품셈 계산 {label} + 직접견적 {label}'])
            self.f(Q,f'{col}{rr}','=IFERROR('+target.lstrip('=')+f'+{col}{total},"미확정")',self.r[k],MONEY);combined.append(ref(Q,f'{col}{rr}'))
        self.finish(Q,total+4);return combined
    def summary(self,components,changes):
        full=(self.r.get('final_cost') or {}).get('total_krw') is not None
        scope='이 표는 직접공사비 집계입니다. 간접비·VAT·전체 공사비는 공사비총괄 시트를 확인하세요.' if full else '직접공사비 집계입니다. 간접공사비·부가세·계약총액은 별도 검토합니다.'
        self.setup(SUMMARY,'산 출 집 계 표',[9,24,31,11,12,19,21,36],['순번','비목','구분','단위','수량','단가(원)','금액(원)','비고'],scope+' 미확정 항목은 0원이 아닙니다.')
        keys=['material_cost_krw','direct_labor_krw','direct_expense_krw'];labels=['직접재료비','직접노무비','직접경비']
        for r,(k,label,target) in enumerate(zip(keys,labels,components),5):
            self.row(SUMMARY,r,[r-4,label,'세부 산출시트 참조','식',1,None,None,'시험 범위 한정'])
            self.f(SUMMARY,f'F{r}',guarded(f'ISNUMBER({target})',target),self.r[k],MONEY);self.f(SUMMARY,f'G{r}',guarded(f'ISNUMBER(F{r})',f'E{r}*F{r}'),self.r[k],MONEY)
        self.row(SUMMARY,9,[None,'직접공사비 합계']);self.w[SUMMARY].merge_cells('B9:F9');self.f(SUMMARY,'G9',guarded('COUNT(G5:G7)=3','SUM(G5:G7)'),self.r['direct_construction_total_krw'],MONEY)
        self.row(SUMMARY,11,[None,'계산 상태']);self.w[SUMMARY].merge_cells('C11:H11');self.f(SUMMARY,'C11',f'=IFERROR(IF(ISNUMBER(G9),IF({changes}>0,"수정본 · 재검토 필요","계산됨(시험용)"),"미확정 · 검토근거 확인"),"미확정")','계산됨(시험용)' if self.r['direct_construction_total_krw'] is not None else '미확정 · 검토근거 확인',None)
        self.row(SUMMARY,12,[None,'설계기준일',self.r['design_date']]);self.row(SUMMARY,13,[None,'적용 기준',self.r.get('document_version','2026 표준품셈 정오표 1차')]);self.row(SUMMARY,14,[None,'원본 실행 ID',str(self.run_id)])
        mode_note=('실무 편집용 · 모든 시트 편집 가능. 수식·문구·서식 변경 시 원본 DB와 달라질 수 있으므로 다시 검토하세요.'
                   if self.mode==EDITABLE else '검증 보존용 · 파란 입력셀만 편집 가능. Excel 검토 메뉴에서 암호 없이 시트 보호를 해제할 수 있습니다.'
                   if self.mode==PROTECTED else '수정 안내: 파란색 셀의 수량·단가만 수정. 규격·품셈·조건·자재 구성 변경은 프로그램에서 다시 산정.')
        for r,t in [(16,mode_note),(17,'작업물량과 별도 자재·임대 물량의 연동 근거가 없으면 독립 입력이다. 작업량을 변경할 때 관련 소요량도 확인.'),(18,'미확정 자료는 앱에서 검토·등록한 후 재출력. 입력 변경 내역과 원문·단가 출처는 검토근거 시트 참조.'),(19,'Excel 파일 수정은 원본 SQLite 설계에 역반영되지 않음. 이 문서는 공식 설계 승인이 아닌 기술 시험 출력.')]:
            self.w[SUMMARY].merge_cells(f'A{r}:H{r}');self.set(SUMMARY,f'A{r}',t,kind='warning');self.w[SUMMARY].row_dimensions[r].height=30
        stage=(self.r.get('final_cost') or {}).get('stage')
        if stage in ('design','provisional'):
            banner={'design':'출력 상태: 발주 전 설계용 · 계획 근거와 프로그램 구간 비교 결과는 공사비총괄 참조 · 공고·계약 정보 미확인',
                    'provisional':'출력 상태: 잠정 검토용 · 가정값과 미확정 항목 포함 · 확정 공사비·승인 결과가 아닙니다.'}[stage]
            self.w[SUMMARY].merge_cells('A20:H20');self.set(SUMMARY,'A20',banner,kind='warning');self.w[SUMMARY].row_dimensions[20].height=30
        self.finish(SUMMARY,9);self.w[SUMMARY].freeze_panes='C5'
        for cell in self.w[SUMMARY][9]:cell.fill=PatternFill('solid',fgColor=LIGHT);cell.border=Border(top=Side(style='medium',color=NAVY))
        if self.r['material_cost_krw']==0:self.set(SUMMARY,'H5','지급/구매 검토 결과 0원')
    def overall(self, review):
        from final_cost import EXCEL_DISPLAY_POLICY, LEGACY_EXCEL_DISPLAY_POLICY, PPS_FIXED_ROWS, VAT_POLICY

        sheet = '공사비총괄'
        policy = review.get('excel_display_policy')
        required_policy = policy==EXCEL_DISPLAY_POLICY
        display_policy = required_policy or policy==LEGACY_EXCEL_DISPLAY_POLICY
        self.w.create_sheet(sheet)
        self.cache[sheet] = {}
        self.w.properties.title = '발주 전 설계 공사비 산출서 (설계용 검토)' if review.get('stage')=='design' else '전체 공사비 산출서 (기술 검증용)'
        note = '직접공사비 집계표와 연결됩니다. 입력을 수정하면 적용 조건·구간·비목 중복을 다시 검토하세요.'
        if display_policy:
            note += ' 표시된 계산 조건이나 과세 구분이 바뀌면 프로그램에서 재검토 후 다시 출력하세요.'
        if required_policy:
            note = '수량·단가·허용 요율은 수정할 수 있습니다. 필수 근거나 산정 조건을 변경하려면 프로그램에서 재검토 후 다시 출력하세요.'
        self.setup(sheet, '전 체 공 사 비 산 출 표', [26,35,17,12,12,17,36,38],
                   ['비목','산정 기준','대상액(원)','원요율(%)','적용률(%)','금액(원)','근거','검토 사유'],
                   note)
        inputs = dict(zip(('material','direct_labor','direct_expense'), (ref(SUMMARY, f'G{r}') for r in (5,6,7))))
        direct = ref(SUMMARY,'G9')
        rounding = 'ROUNDDOWN' if review['rounding']=='floor' else 'ROUND'
        band = review['direct_band']
        conditions = [f'ISNUMBER({direct})']
        total = len(review['rows'])+9
        vat_guard = None
        if band:
            conditions.append(f'{direct}>={band[0]}')
            if band[1] is not None:
                conditions.append(f'{direct}<{band[1]}')
        contract = review.get('contract_type')
        bounds = f'{band[0]:,}원 이상 ~ {band[1]:,}원 미만' if band and band[1] is not None else f'{band[0]:,}원 이상' if band else '별도 구간 없음'
        round_label = '절사' if rounding=='ROUNDDOWN' else '반올림'
        tax_label = '표준 과세' if review['tax']=='taxable' else '면세·비과세'
        stage = review.get('stage')
        planned = stage=='design'
        meta = [('기준·버전',review['version'],review['source']),('검토자·원 단위',review['reviewer'],round_label),
                ('공종·설계기준일(입찰공고일 아님)' if planned else '공종·입찰공고일',review['trade'],review['notice_date']),
                ('계획 공사기간(일)' if planned else '공사기간(일)',review['days']),
                ('설계 추정가격(=설계 공급가액) / 설계 추정금액(원)' if planned else '추정가격 / 추정금액(원)',review['estimated_price'],review['estimated_amount']),
                ('직접공사비 요율 구간',bounds),('과세 구분',tax_label)]
        if contract:
            meta.append(('계약상 공사 구분',contract))
            for key,label in (('admin','일반관리비'),('profit','이윤')):
                low,high = review[f'{key}_price_band']
                limit = f'{low:,}원 이상' + (f' ~ {high:,}원 미만' if high is not None else '')
                meta.append((f'{label} 추정가격 구간',limit))
        display_guard = None
        if display_policy:
            mode_label = '조달청 기준' if review['mode']=='pps' else '회사 기준'
            mode_row = total+2+len(meta)
            expected_cells = {f'B{mode_row}':mode_label,f'B{total+2}':review['version'],
                              f'C{total+3}':round_label,f'B{total+7}':bounds,f'B{total+8}':tax_label}
            meta.append(('적용 기준',mode_label))
            if contract:
                expected_cells.update({f'B{total+4}':review['trade'],f'C{total+4}':review['notice_date'],
                                       f'B{total+9}':contract,f'B{total+10}':meta[8][1],f'B{total+11}':meta[9][1]})
            else:
                # These fields describe the PPS basis and do not apply in company mode.
                meta[2:5] = [(row[0],) for row in meta[2:5]]
                expected_cells.update({f'{col}{total+offset}':None for col,offset in
                                       (('B',4),('C',4),('B',5),('B',6),('C',6))})
            meta.append(('표시 조건 검증',))
            status_cell = f'B{mode_row+1}'
            if required_policy:
                expected_cells.update({f'C{total+2}':review['source'],f'B{total+3}':review['reviewer']})
                status_checks = [*conditions]
                material_count=len(self.r['material_rows'])
                reviewed_materials=self.r.get('material_scope_policy')=='body-allocation-v1'
                if material_count and reviewed_materials:
                    status_checks.append(f'COUNTIF({ref(MAT, f"Q5:Q{4+material_count}")},"확인")={material_count}')
                if review.get('workflow')=='guided-v1':
                    if review.get('stage') in ('design','provisional') and self.r.get('direct_construction_total_krw') is not None:
                        # Band self-consistency cannot be re-verified in Excel: any direct-cost edit must go back to the app.
                        status_checks.append(f'ROUND({direct},0)={int(self.r["direct_construction_total_krw"])}')
                    expected_cells[f'B{mode_row+2}']=review['pps_basis']
                    meta.append(('적용 계획 근거(공고 문서 아님)' if planned else '조달청 기준 적용 문서',review['pps_basis']))
                    if amounts:=review.get('contract_amounts'):
                        status_checks.append(f'{direct}<={amounts["net"]}')
                        for label,value in (
                            ('도급 공급가액 / VAT',f'{amounts["net"]:,}원 / {amounts["vat"]:,}원'),
                            ('도급자 설치 지급액 / VAT',f'{amounts["furnished"]:,}원 / {amounts["furnished_vat"]:,}원'),
                            ('현재 내역 총공사금액 (VAT 포함)',f'{amounts["safety_total"]:,}원'),
                            ('고용보험 총공사금액 (VAT 제외)',f'{amounts["employment_total"]:,}원'),
                            ('계약금액 구성 근거',amounts['basis']),
                        ):
                            expected_cells[f'B{total+2+len(meta)}']=value
                            meta.append((label,value))
                        count=sum(m['supply']=='provided' for m in self.r['material_rows'])
                        if count and not reviewed_materials:
                            status_checks.append(f'COUNTIF({ref(MAT, f"Q5:Q{4+len(self.r['material_rows'])}")},"확인")={count}')
                    else:
                        facts=review.get('facts',{})
                        for key in ('safety_total','employment_total'):
                            ceiling=facts.get(key)
                            if ceiling and str(ceiling).isdecimal() and (key=='safety_total' or facts.get('employment_contractor')=='unregistered'):
                                status_checks.append(f'{direct}<={int(ceiling)}')
                display_guard = f'{status_cell}="확인"'
            else:
                checks = ','.join(displayed_text(cell,value) for cell,value in expected_cells.items())
                display_guard = f'AND({checks})'
                self.f(sheet,status_cell,guarded(display_guard,'"확인"'),'확인',fmt=None)
                conditions.append(display_guard)
        if contract:
            price = f'B{total+6}'
            scope_checks = [*conditions, f'ISNUMBER({price})', f'{price}>0',
                            f'{price}=INT({price})', f'{price}<=C{total+6}',
                            f'C{total+6}={review["estimated_amount"]}', f'B{total+5}={review["days"]}',
                            f'B{total+4}="{review["trade"]}"', f'C{total+4}="{review["notice_date"]}"',
                            f'B{total+9}="{contract}"']
        for row, part in enumerate(review['rows'],5):
            self.row(sheet,row,[part['label'],part['basis_label'],None,None,None,None,part['source'],part['reason']])
            if required_policy:
                if part['basis_label']:
                    expected_cells[f'B{row}'] = part['basis_label']
                if not contract or part['original_rate'] is not None or part['key']=='vat':
                    expected_cells[f'G{row}'] = part['source']
                if part['required_reason']:
                    expected_cells[f'H{row}'] = part['reason']
                if part['key']!='vat' and part['kind'] in ('exclude','amount'):
                    status_checks.extend((f'ISNUMBER(F{row})',f'F{row}={part["amount_krw"]}'))
                if part['key']=='indirect_material':
                    status_checks.append(f'C{row}>0')
                if part.get('fixed_base_krw') is not None:
                    status_checks.extend((f'ISNUMBER(C{row})',f'C{row}={part["fixed_base_krw"]}'))
            refs = ','.join(inputs[key] for key in part['basis'])
            if refs:
                valid = f'COUNT({refs})={len(part["basis"])}'
                if part['key']=='vat' and 'adjustment' in inputs:
                    valid=f'AND({valid},SUM({refs})>0)'
                self.f(sheet,f'C{row}',guarded(valid,f'SUM({refs})'),part['base_krw'],MONEY)
            if part['original_rate'] is not None:
                self.set(sheet,f'D{row}',float(part['original_rate']),fmt=QFMT)
                if required_policy:
                    status_checks.extend((f'ISNUMBER(D{row})',f'D{row}={part["original_rate"]}'))
            if part['key']=='vat' and review.get('vat_policy')==VAT_POLICY:
                r,x,amount_cell = f'E{row}',f'C{row}',f'F{row}'
                fixed = int(part['rate']) if review['tax']=='taxable' else 0
                self.set(sheet,r,fixed,fmt=QFMT,comment='과세 구분과 VAT는 프로그램에서 검토 후 다시 출력하세요.')
                expected = f'{rounding}({x}*{fixed}/100,0)' if fixed else '0'
                checks = [f'ISNUMBER({x})',f'ISNUMBER({r})',f'{r}={fixed}']
                if required_policy:
                    status_checks.extend(checks)
                if display_guard:
                    checks.append(display_guard)
                valid = f'AND({",".join(checks)})'
                self.f(sheet,amount_cell,guarded(valid,expected),part['amount_krw'],MONEY)
                vat_guard = f'AND({valid},ISNUMBER({amount_cell}),{amount_cell}={expected})'
                conditions.append(vat_guard)
            elif contract and part['key'] in PPS_FIXED_ROWS:
                r,x,amount_cell = f'E{row}',f'C{row}',f'F{row}'
                fixed = part['rate']
                self.set(sheet,r,float(fixed),fmt=QFMT,comment='공식 요율입니다. 적용 구간이 바뀌면 프로그램에서 다시 계산하세요.')
                low,high = review[f'{part["key"]}_price_band']
                checks = [*scope_checks, f'{price}>={low}', f'ISNUMBER({x})', f'ISNUMBER({r})', f'{r}={fixed}']
                if high is not None:
                    checks.append(f'{price}<{high}')
                valid = f'AND({",".join(checks)})'
                expected = f'{rounding}({x}*{fixed}/100,0)'
                self.f(sheet,amount_cell,guarded(valid,expected),part['amount_krw'],MONEY)
                conditions.append(f'AND({valid},ISNUMBER({amount_cell}),{amount_cell}={expected})')
            elif part['kind']=='rate':
                r,x = f'E{row}',f'C{row}'
                self.set(sheet,r,float(part['rate']),kind='input',fmt=QFMT,comment='요율 수정 후 적용 근거 및 계산을 다시 검토하세요.')
                unrounded=f'{x}*{r}/100'
                if part['extra_round'] is not None:
                    unrounded=f'ROUND({unrounded},{part["extra_round"]})'
                guard=f'AND(ISNUMBER({x}),ISNUMBER({r}),{r}>0,{r}<=100)'
                expected=f'{rounding}({unrounded},0)'
                if required_policy and review.get('workflow')=='guided-v1' and part.get('review_status')=='automatic':
                    status_checks.extend((f'{r}={part["rate"]}',f'ISNUMBER(F{row})',f'F{row}={expected}'))
                self.f(sheet,f'F{row}',guarded(guard,expected),part['amount_krw'],MONEY)
            else:
                self.set(sheet,f'F{row}',part['amount_krw'],kind='warning' if part['amount_krw'] is None else 'text',fmt=MONEY)
            inputs[part['key']]=f'F{row}'
        vat = inputs['vat']
        tax_base=f'C{row}'
        for rr, label, cell, expected in ((row+2,'직접공사비 합계',direct,self.r['direct_construction_total_krw']),
                                            (row+3,'공급가액',tax_base,review['subtotal_krw']),
                                            (row+4,'부가가치세',vat,review['vat_krw'])):
            valid = vat_guard if cell==vat and vat_guard else f'ISNUMBER({cell})'
            self.row(sheet,rr,[label]); self.f(sheet,f'F{rr}',guarded(valid,cell),expected,MONEY)
        total_condition = 'AND('+','.join([*conditions,f'ISNUMBER({vat})',f'ISNUMBER({tax_base})'])+')'
        self.row(sheet,total,['전체 공사비']);self.f(sheet,f'F{total}',guarded(total_condition,f'{tax_base}+{vat}'),review['total_krw'],MONEY)
        if 'adjustment' in inputs:
            self.row(sheet,total+1,['단수조정 전 공급가액'])
            change=inputs['adjustment']
            self.f(sheet,f'F{total+1}',guarded(f'COUNT({tax_base},{change})=2',f'{tax_base}-{change}'),
                   review['subtotal_before_adjustment_krw'],MONEY)
        if planned:
            derivation = review.get('derivation') or {}
            meta += [('업무 단계',review.get('stage_label','')),
                     ('산정 방식',str(derivation.get('note',''))),
                     ('출력 상태','발주 전 설계용 검토 완료. 입찰공고·계약 정보는 확인하지 않았으며 법적 승인이 아닙니다. 공고 후 계약정보로 다시 확정하세요.')]
            if derivation.get('basis'):
                if required_policy:
                    expected_cells[f'B{total+2+len(meta)}']=derivation['basis']
                meta.append(('구간 산정 방법 확인 근거',derivation['basis']))
        applicability=review.get('safety_applicability') or {}
        if applicability.get('total_krw') is not None:
            amount=f'{applicability["total_krw"]:,}원'
            state='적용 대상' if applicability['applies'] else '2천만 원 기준 미달'
            if required_policy:
                expected_cells[f'B{total+2+len(meta)}']=amount
                expected_cells[f'C{total+2+len(meta)}']=state
            meta.append(('산안비 적용 판단 금액 (VAT 포함)',amount,state))
        if comparison:=review.get('unit_total_comparison'):
            for label,value in (('단가계약 계획 대조 총액 (VAT 포함)',f'{comparison["planned_krw"]:,}원'),
                                ('단가계약 설계 비교액 (VAT 포함)',f'{comparison["design_krw"]:,}원'),
                                ('단가계약 금액·범위 대조 근거',comparison['basis'])):
                if required_policy:
                    expected_cells[f'B{total+2+len(meta)}']=value
                meta.append((label,value))
        for rr, values in enumerate(meta,total+2):self.row(sheet,rr,values)
        if display_policy:
            for cell,value in expected_cells.items():
                if value is not None:
                    self.w[sheet][cell].number_format='@'
        if required_policy:
            for index,(cell,value) in enumerate(expected_cells.items(),5):
                if value is None:
                    status_checks.append(f'ISBLANK({cell})')
                else:
                    # Cell references keep approved quotes, line breaks and long notes out of formulas.
                    self.set(sheet,f'I{index}',value,fmt='@')
                    status_checks.append(f'EXACT({cell},$I${index})')
            self.f(sheet,status_cell,guarded(f'AND({",".join(status_checks)})','"확인"'),'확인',fmt=None)
            self.f(sheet,f'C{mode_row+1}',f'=IF({status_cell}="확인","","Excel에서 요율·금액·조건·수량을 바꾸면 공식 근거와 달라져 합계를 미확정으로 표시합니다. 앱에서 다시 검토한 뒤 출력하세요.")','',fmt=None)
        self.finish(sheet,total)
        if required_policy:
            ws = self.w[sheet]
            ws.column_dimensions['I'].hidden = True
            ws.print_area = f'A1:H{total+1+len(meta)}'

    def provisional(self, review):
        """Values for internal review only: confirmed amounts, unresolved rows and assumptions stay separate."""
        sheet='잠정검토'
        self.w.create_sheet(sheet);self.cache[sheet]={}
        info=review.get('provisional') or {}
        self.setup(sheet,'잠 정 검 토 (확정 공사비 아님)',[26,16,19,70],['비목','상태','금액(원)','근거 · 미확정 사유'],
                   '가정값과 미확정 항목을 포함한 내부 검토용입니다. 미확정은 0원이 아니며 공식 확인·승인 결과로 쓸 수 없습니다.')
        r=5
        amounts=[]
        checks=[]
        for label,key in (('직접재료비','material_cost_krw'),('직접노무비','direct_labor_krw'),('직접경비','direct_expense_krw')):
            value=self.r.get(key);self.row(sheet,r,[label,'계산됨' if value is not None else UNKNOWN,None,'직접공사비 산출'])
            self.set(sheet,f'C{r}',value if value is not None else UNKNOWN,kind='text' if value is not None else 'warning',fmt=MONEY)
            checks.append(f'C{r}={ref(SUMMARY,f"G{r}")}')
            amounts.append(f'C{r}');r+=1
        for row in review['rows']:
            value=row['amount_krw']
            status={'excluded':'제외(근거 확인)','automatic':'공식 요율 자동','reviewed':'감독자 입력'}.get(row.get('review_status'),UNKNOWN if value is None else '계산됨')
            evidence={'assumption':'가정값','documented':'문서 확인'}.get(row.get('plan_evidence'),status)
            self.row(sheet,r,[row['label'],evidence if value is not None else UNKNOWN,None,row.get('reason') or row.get('issue') or row.get('source','')])
            self.set(sheet,f'C{r}',value if value is not None else UNKNOWN,kind='text' if value is not None else 'warning',fmt=MONEY)
            expected=str(value) if value is not None else f'"{UNKNOWN}"'
            checks.append(f'C{r}={expected}')
            if row['key']!='vat':amounts.append(f'C{r}')
            r+=1
        condition=f'AND({",".join(checks)})'
        if self.r['direct_construction_total_krw'] is not None:
            condition=f'AND({condition},{ref(SUMMARY,"G9")}={self.r["direct_construction_total_krw"]})'
        self.row(sheet,r+1,['계산된 부분 합계 (VAT 제외)','잠정'])
        self.f(sheet,f'C{r+1}',guarded(condition,'SUM('+','.join(amounts)+')'),sum(x for x in (self.r.get('material_cost_krw'),self.r.get('direct_labor_krw'),self.r.get('direct_expense_krw')) if x is not None)+sum(x['amount_krw'] for x in review['rows'] if x['amount_krw'] is not None and x['key']!='vat'),MONEY)
        self.set(sheet,f'D{r+1}','가정값이 포함될 수 있습니다. 입력을 수정하면 앱에서 다시 계산하세요.',kind='warning')
        lines=[('잠정 총액(VAT 포함)',info.get('total_krw'),'모든 비목이 가정·검토로 산정된 경우에만 표시'),
               ('구간 비교 범위(최소~최대)',None if not info.get('range_krw') else f"{info['range_krw'][0]:,}원 ~ {info['range_krw'][1]:,}원",'구간 후보가 하나로 정해지지 않을 때')]
        r+=3
        for label,value,note in lines:
            self.row(sheet,r,[label,'잠정',None,note])
            if value is None:
                self.set(sheet,f'C{r}',UNKNOWN,kind='warning')
            else:
                self.f(sheet,f'C{r}',guarded(condition,str(value) if isinstance(value,int) else f'"{value}"'),value,MONEY)
            r+=1
        r+=1;self.row(sheet,r,['가정값','','','사유']);r+=1
        for a in info.get('assumptions') or [{'key':'(없음)','value':'','reason':''}]:
            self.row(sheet,r,[a['key'],str(a['value']),None,a['reason']]);r+=1
        derivation=review.get('derivation') or {}
        self.row(sheet,r+1,['프로그램 구간 비교',derivation.get('status'),None,derivation.get('note')]);r+=2
        if comparison:=review.get('unit_total_comparison'):
            for label,key in (('단가계약 계획 대조 총액 (VAT 포함)','planned_krw'),('단가계약 설계 비교액 (VAT 포함)','design_krw')):
                self.row(sheet,r,[label,'비교',None,comparison['basis']])
                self.f(sheet,f'C{r}',guarded(condition,str(comparison[key])),comparison[key],MONEY)
                r+=1
        for issue in dict.fromkeys(review.get('blockers',[])):
            self.row(sheet,r,['검토 사항',None,None,issue]);r+=1
        self.row(sheet,r+1,['설계기준일',self.r['design_date']]);self.finish(sheet,r+1)

    def labor_summary(self):
        from ui_controller import item_costs
        self.setup(SUMMARY,'직 접 노 무 비 집 계 표',[10,44,18,18,21,53],
                   ['순번','작업 / 비목','검토 상태','확인된 소계(원)','직접노무비(원)','미확정 사유 / 근거'],
                   '승인된 품셈 공량과 노임을 산정합니다. 순서대로 직종별 원 미만 절사 차액을 각 품에 배분합니다.')
        by_item=item_costs(self.r,self.inp)
        quote={q['item']:q for q in self.r['quote_rows']}
        amounts=[]
        for r,(item,cost) in enumerate(zip(self.r['items'],by_item),10):
            n=item['item'];held='labor' in cost['missing']
            reason=' / '.join([*item['quantity_result']['blockers'],*cost['reasons']])
            self.row(SUMMARY,r,[n,item['work_name'],'검토 필요' if held else '산출',None,None,reason])
            refs=self.item_labor[n]
            if n in quote:
                q=quote[n]
                self.set(SUMMARY,f'D{r}',q['components']['labor'],kind='source',fmt=MONEY)
                self.set(SUMMARY,f'F{r}',f"직접견적 {q['source']} · {q['source_date']} · {q['scope']} · 검토 {q['reviewer']}")
            elif refs:
                known=cost['labor'] if any(self.cache[LAB][x.split('!')[-1]]!=UNKNOWN for x in refs) else None
                self.f(SUMMARY,f'D{r}',guarded(f'COUNT({",".join(refs)})>0',f'SUM({",".join(refs)})'),known,MONEY)
            if held:
                self.set(SUMMARY,f'E{r}',UNKNOWN,kind='warning')
            else:
                self.f(SUMMARY,f'E{r}',guarded(f'ISNUMBER(D{r})',numeric_sum(refs) if refs else f'D{r}'),cost['labor'],MONEY)
            amounts.append(f'E{r}')
        self.row(SUMMARY,5,[None,'직접노무비'])
        self.f(SUMMARY,'E5',f'=IFERROR({numeric_sum(amounts)},"미확정")',self.r['direct_labor_krw'],MONEY)
        self.row(SUMMARY,6,[None,'간접노무비 · 재료비 · 경비 · 제비율 · VAT','미산정',None,None,'선택 비용은 프로그램의 직접공사비 단계에서 검토합니다.'])
        self.row(SUMMARY,7,[None,'설계기준일',self.r['design_date']])
        self.row(SUMMARY,9,['순번','작업','검토 상태','확인된 소계(원)','직접노무비(원)','근거 / 확인할 조건'])
        self.finish(SUMMARY,5)

    def build(self,path):
        q,alloc=self.quantities();wage,item,eq=self.labor(q)
        if self.labor_only:
            self.labor_summary()
            self.review_sheet()
        else:
            expense=self.expenses(item,eq);mat=self.materials(alloc,item);parts=[mat,wage,expense]
            if any('direct_quote' in it for it in self.r['items']):parts=self.quotes(parts)
            changes=self.review_sheet();self.summary(parts,changes)
        review = self.r.get('final_cost')
        if review and review['total_krw'] is not None:
            self.overall(review)
        elif review and review.get('stage')=='provisional':
            self.provisional(review)
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
        if path.exists():raise FileExistsError('output already exists')
        for ws in self.w:
            for row in ws:
                for cell in row:
                    if cell.data_type=='f' and len(cell.value)>8192:raise ValueError('Excel formula length exceeded')
        fd,staged=tempfile.mkstemp(suffix='.xlsx',dir=path.parent);os.close(fd)
        try:
            self.w.save(staged);write_caches(Path(staged),self.cache,self.w.sheetnames);os.replace(staged,path)
        finally:
            if os.path.exists(staged):os.unlink(staged)
        return self.cache

def export_run(con,run_id,out,mode=None):
    row=con.execute('SELECT * FROM direct_cost_runs WHERE run_id=?',(run_id,)).fetchone()
    if row is None:raise ValueError('direct-cost run not found')
    if row['engine_version']!='0.5.0-test':raise ValueError('unsupported run version')
    inp=json.loads(row['input_json']);result=json.loads(row['result_json'])
    if result['wage_version_id']!=row['wage_version_id'] or result['document_hash']!=row['document_hash']:raise ValueError('snapshot metadata mismatch')
    from duplicate_scope import inspect, reviews
    from small_quantity import EXTERNAL, EXTERNAL_REVIEW, COMPOSITE
    from general_conditions import rate_basis_issues
    from work_intent import scope_issue
    from db_engine import scaffold_scope_hold
    evaluated=[]
    for i,(item, recorded) in enumerate(zip(inp['items'],result['items'],strict=True),1):
        name, answers, qr = item['work_name'], item.get('answers',{}), recorded['quantity_result']
        if qr['resources'] or 'direct_quote' in recorded:
            integrated=(qr.get('division')=='공통' and (qr.get('code') or '').startswith('2-7-')
                        and not scaffold_scope_hold(name))
            if scope_issue(name,answers.get('work_scope'),integrated) or answers.get('small_quantity') in (EXTERNAL,EXTERNAL_REVIEW):
                raise ValueError('저장 실행의 작업 범위 또는 외부 제약을 다시 검토하고 새로 산출하세요.')
            if qr.get('small_quantity') and answers.get('small_quantity_basis_choice')!=answers.get('small_quantity'):
                raise ValueError('저장 실행의 현재 1-2-9 방식에 대한 근거를 다시 확인하세요.')
            if any(rate_basis_issues(e) for g in (answers.get('general_conditions') or {}).values()
                   for e in g.get('entries',[])):
                raise ValueError('저장 실행의 현재 할증률과 조정 근거를 다시 확인하세요.')
        evaluated.append((i,item,name,qr))
    if any(not group['confirmed'] for group in inspect(evaluated,reviews(inp.get('duplicate_reviews',{})))):
        raise ValueError('저장 실행의 중복 작업을 검토하고 새로 산출하세요.')
    scaffold_bands={D(r.get('base_daily_output',r['daily_output'])) for _,_,_,qr in evaluated
                    if qr.get('code')=='2-7-1' and qr.get('division')=='공통'
                    for r in qr['resources'] if 'daily_output' in r}
    if len(scaffold_bands)>1 and any(qr.get('code')=='2-7-1' and
                                    (qr.get('small_quantity') or {}).get('choice')==COMPOSITE
                                    for _,_,_,qr in evaluated):
        raise ValueError('강관비계 혼재 규격은 1-2-9 [주]③으로 다시 검토하세요.')
    return Export(inp,result,run_id,mode).build(out)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',type=Path,default=BASE/'local_direct.sqlite');sub=p.add_subparsers(dest='cmd',required=True)
    x=sub.add_parser('export');x.add_argument('run_id',type=int);x.add_argument('output',type=Path)
    x=sub.add_parser('calculate');x.add_argument('input',type=Path);x.add_argument('output',type=Path)
    for command in sub.choices.values():
        command.add_argument('--mode',choices=(EDITABLE,PROTECTED),default=EDITABLE)
    args=p.parse_args()
    if args.output.suffix.lower()!='.xlsx':p.error('output must be .xlsx')
    if args.output.exists():p.error('output exists; choose a new path')
    with closing(connect(args.db)) as c:
        rid=args.run_id if args.cmd=='export' else save_run(c,load_json(args.input))[0]
        export_run(c,rid,args.output,args.mode)
    print(f'Exported run {rid}: {args.output}')
if __name__=='__main__':main()

