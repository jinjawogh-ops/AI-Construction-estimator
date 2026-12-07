"""Local-only v0.7 wizard, using v0.6's deterministic engines.
Run: python local_app.py --pdf <exact registered PDF> [--data-dir PATH]
"""
from __future__ import annotations
import argparse, hashlib, hmac, json, os, secrets, sys, threading, webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from errno import EADDRINUSE
import fitz
import source_registry
from db_engine import PDF_HASH, dumps, seed
from material_engine import connect, evaluate_direct_cost, evaluate_labor_scope, save_run
from labor_engine import seed_wages, read_version
from standard_rules import migrate
import source_freshness
import ui_manage
from ai_assist.http_api import ai_dispatch
from ai_assist.runner import SendGate
from excel_export import EDITABLE, export_run, output_mode
from ui_controller import (TRADES, SPECIAL, GENERAL, empty_draft, prepare_item, project,
    summarize, save_draft, load_draft, list_drafts, pin_wage, route)

BASE=Path(__file__).resolve().parent
MAX_BODY=2_000_000
PROVISIONAL_NOT_APPROVABLE='잠정 검토는 가정값과 미확정 항목을 포함하므로 승인하거나 확정 Excel로 출력할 수 없습니다. 발주 전 설계 또는 공고·계약정보 확인 단계로 다시 산정하세요.'
FULL_REVIEW_REQUIRED='전체 공사비 조건을 다시 계산하고, 표시된 결과를 확인해 Excel 출력을 승인하세요.'
DESIGN_OPERATIONS={'/api/analyze','/api/ai/analyze','/api/preview','/api/approve-full-cost','/api/export','/api/export-run'}

class LocalServer(HTTPServer):
    def __init__(self,addr,pdf,data_dir):
        super().__init__(addr,Handler)
        try:self.initialize(pdf,data_dir)
        except BaseException:
            self.server_close()
            raise
        self.host=f'127.0.0.1:{self.server_port}';self.url='http://'+self.host

    def initialize(self,pdf,data_dir):
        if hashlib.sha256(pdf.read_bytes()).hexdigest()!=PDF_HASH:
            raise ValueError('기본 원문이 2026 표준품셈 정오표 1차 반영본의 SHA-256과 다릅니다. README의 원문을 확인하세요.')
        self.pdf=pdf.resolve();self.data=data_dir.resolve();self.data.mkdir(parents=True,exist_ok=True)
        self.db=self.data/'estimate.sqlite';self.index=self.data/'estimate_search.sqlite'
        backup=migrate(self.db)  # TASK-004 rule table; an existing database is copied first
        if backup:print('Database backed up before migration:',backup.name,file=sys.stderr)
        backup=source_freshness.migrate(self.db)  # TASK-005 check log
        if backup:print('Database backed up before migration:',backup.name,file=sys.stderr)
        backup=ui_manage.migrate(self.db)  # TASK-006A screen tables
        if backup:print('Database backed up before migration:',backup.name,file=sys.stderr)
        self.ai=None;self.staged={}  # local-only assistant (lazy) and wage material waiting for review
        self.ai_send_gate=SendGate();self.ai_settings_lock=threading.RLock();self.ai_daily_limit=100
        self.allow_ai=True;self.ai_key=''  # optional AI; no provider/key at startup
        with closing(connect(self.db)) as c:
            seed(self.pdf,c,self.index)
            # TASK-011B: a public copy may omit the bundled reference wages until their redistribution is confirmed
            if (Path(__file__).resolve().parent/'wage_seed_2026H2.json').exists():seed_wages(c)
            else:print('Bundled reference wages are not included. Register the official wage file on the 노임 자료 screen.',file=sys.stderr)
        self.token=secrets.token_urlsafe(32)
        self._full_review_key=secrets.token_bytes(32)

    def full_review_receipt(self,purpose,inputs,result,design_id):
        payload=dumps([purpose,design_id,inputs,result]).encode('utf-8')
        return hmac.digest(self._full_review_key,payload,'sha256').hex()

    def matches_full_review(self,receipt,purpose,inputs,result,design_id):
        return (isinstance(receipt,str) and len(receipt)==64 and receipt.isascii()
                and hmac.compare_digest(receipt,self.full_review_receipt(purpose,inputs,result,design_id)))

class Handler(BaseHTTPRequestHandler):
    server_version='LocalEstimate/0.7'
    def log_message(self,fmt,*args):
        # Only route/status to stdout; never request body or credentials.
        print('%s %s' % (self.command, urlsplit(self.path).path),file=sys.stderr)
    def send(self,body,status=200,mime='application/json; charset=utf-8',filename=None):
        self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers();self.wfile.write(body)
    def js(self,v,status=200):self.send(json.dumps(v,ensure_ascii=False,allow_nan=False).encode('utf-8'),status)
    def authorized(self,api=False):
        if self.headers.get_all('Host') != [self.server.host]:return False
        if self.headers.get_all('Origin') not in (None,[self.server.url]):return False
        if not api:return True
        tokens=self.headers.get_all('X-Local-Token',[])
        return len(tokens)==1 and tokens[0].isascii() and secrets.compare_digest(tokens[0],self.server.token)
    def do_GET(self):
        if not self.authorized():return self.js({'error':'Local host only'},403)
        path=urlsplit(self.path).path
        if path=='/':
            return self.send((BASE/'ui/index.html').read_text(encoding='utf-8').replace('__LOCAL_TOKEN__',self.server.token).encode('utf-8'),mime='text/html; charset=utf-8')
        if path in ('/app.js','/manage.js','/author.js','/style.css'):
            return self.send((BASE/'ui'/path[1:]).read_bytes(),mime='text/javascript; charset=utf-8' if path.endswith('.js') else 'text/css; charset=utf-8')
        return self.js({'error':'not found'},404)
    def do_POST(self):
        if not self.authorized(True):return self.js({'error':'로컬 세션 인증 실패. 화면을 새로고침하세요.'},403)
        try:
            if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('JSON 요청만 허용합니다.')
            length=int(self.headers.get('Content-Length','0'))
            limit=ui_manage.MAX_UPLOAD if urlsplit(self.path).path in ui_manage.UPLOAD_PATHS else MAX_BODY
            if not 0<length<=limit:raise ValueError('요청 크기 제한을 초과했습니다.')
            def invalid(_):raise ValueError('유효하지 않은 수치')
            data=json.loads(self.rfile.read(length),parse_constant=invalid)
            if not isinstance(data,dict):raise ValueError('잘못된 입력입니다.')
            body,status,mime,filename=dispatch(self.server,urlsplit(self.path).path,data)
            return self.send(body,status,mime,filename)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            return  # A browser may stop waiting for a read before the local calculation finishes.
        except (ValueError,TypeError,KeyError,OverflowError,AttributeError) as ex:
            self.js({'error':str(ex)[:500] or '입력값 확인 필요'},400)
        except Exception as ex:
            print('Internal error:',type(ex).__name__,file=sys.stderr);self.js({'error':'로컬 처리 오류. 입력과 설치 상태를 확인하세요.'},500)


def dispatch(server,path,data):
    """Same route logic used by HTTP and offline browser QA; no external transport."""
    def js(v,status=200):return json.dumps(v,ensure_ascii=False,allow_nan=False).encode('utf-8'),status,'application/json; charset=utf-8',None
    def binary(body,mime,filename=None):return body,200,mime,filename
    with closing(connect(server.db)) as c:
        application=None
        ai_item=data.get('item') or {}
        if path in DESIGN_OPERATIONS and (path!='/api/ai/analyze' or
                route(ai_item.get('work_name') or '') in ('scaffold','insulation')):
            context=data if path in ('/api/analyze','/api/ai/analyze') else data.get('draft')
            if path=='/api/export-run':
                run=c.execute('SELECT input_json,document_hash FROM direct_cost_runs WHERE run_id=?',(data.get('run_id'),)).fetchone()
                if run is None:return js({'error':'저장 실행 번호를 확인하세요.'},400)
                context={**json.loads(run['input_json']),'document_hash':run['document_hash']}
            if not isinstance(context,dict):raise ValueError('설계 입력을 확인하세요.')
            application=source_registry.standard_application(c,context)
            items=context.get('items')
            if path in ('/api/preview','/api/approve-full-cost','/api/export') and (
                context.get('item_edit_pending') or isinstance(items,list) and any(
                    isinstance(item,dict) and item.get('special_review_pending') for item in items)):
                return js({'error':'현재 작업 수정 또는 바뀐 특수 작업조건을 적용한 뒤 계산·출력하세요.'},409)
            status=application['status']
            if status not in ('applicable','comparison'):
                return js({'error':application['message'],'standard_application':application},409)
            if status=='comparison' and path in ('/api/approve-full-cost','/api/export','/api/export-run'):
                return js({'error':source_registry.COMPARISON_OUTPUT_HOLD,'standard_application':application},409)
            if path=='/api/ai/analyze' and application['document_hash']!=PDF_HASH:
                return js({'error':source_registry.STANDARD_DATE_HOLD,'standard_application':application},409)
        if path.startswith('/api/ai/'):
            ui_manage.assistant(server)
            body,code,mime,filename=ai_dispatch(server,path,data)
            if application and code==200:return js({**json.loads(body),'standard_application':application})
            return body,code,mime,filename
        if path=='/api/info':
            from final_cost import (STAGES, CONTRACT_TYPES, LABELS, PPS_FIXED_ROWS, TRADES as FINAL_TRADES, REVIEW_FACTS, ENV_CLASSES,
                                    SAFETY_CLASSES, SAFETY_BANDS, RENTAL_CLASSES, NOTICE, SAFETY_SOURCE, SAFETY_GUIDE, EMPLOYMENT_SOURCE, SITE_SAFETY_SOURCE)
            source=dict(c.execute('SELECT title,version,page_count,latest_status,sha256,source_url FROM documents WHERE sha256=?',(PDF_HASH,)).fetchone())
            source['application']=source_registry.BASE_STANDARD_APPLICATION
            wages=[{'version_id':r['version_id'],**{k:v for k,v in read_version(r).items() if k in ('effective_date','title','review_status')},'jobs':len(read_version(r)['rates'])}
                for r in c.execute('SELECT * FROM wage_versions ORDER BY effective_date DESC,registered_at')]
            return js({'source':source,'source_versions':source_registry.calculation_versions(c),'trades':TRADES,'special':SPECIAL,'material_categories':[{'key':k,'label':v[0],'cap':v[1]} for k,v in GENERAL.items()],'draft':empty_draft(),'drafts':list_drafts(c),'wages':wages,'freshness':source_freshness.status(c),'wage_count':max((w['jobs'] for w in wages),default=0),'rule_count':len(ui_manage.latest_rules(c)),'mode':'local reviewed pilot','final_cost_rows':LABELS,'final_cost_trades':FINAL_TRADES,'contract_types':CONTRACT_TYPES,'stages':STAGES,'pps_fixed_rows':PPS_FIXED_ROWS,
                       'external_ai_allowed':bool(getattr(server,'allow_ai',False)),
                       'ai_active':ui_manage.ai_state(server)['active'], 'ai_provider':ui_manage.ai_state(server)['provider'],
                       'pps_review':{'facts':REVIEW_FACTS,'environment':{key:v[0] for key,v in ENV_CLASSES.items()},'safety':SAFETY_CLASSES,'safety_bands':SAFETY_BANDS,'rental':{key:v[0] for key,v in RENTAL_CLASSES.items()},'notice':NOTICE,'safety_source':SAFETY_SOURCE,'safety_guide':SAFETY_GUIDE,'employment_source':EMPLOYMENT_SOURCE,'site_safety_source':SITE_SAFETY_SOURCE}})
        if path=='/api/freshness-record':  # a person records what they checked; nothing is downloaded or replaced
            source_freshness.record(c,data.get('source'),data.get('result'),data.get('checker'),data.get('note'),published_on=data.get('published_on') or None)
            return js({'freshness':source_freshness.status(c)})
        if path=='/api/freshness-check':
            source_freshness.check_public(c,data.get('source'),'공식 공개 목록')
            return js({'freshness':source_freshness.status(c)})
        if path=='/api/analyze':
            item=data.get('item',{}); digest=data.get('document_hash',PDF_HASH)
            _, idx=source_registry.version_paths(server,c,digest)
            prepared=ui_manage.enrich(server,c,item,prepare_item(c,idx,item,document_hash=digest,require_selection=True),digest)
            return js({**prepared,'standard_application':application})
        if path=='/api/preview':
            d=data['draft'];_,idx=source_registry.version_paths(server,c,d.get('document_hash',PDF_HASH))
            scope=data.get('scope','direct')
            if scope not in ('direct','labor'):
                raise ValueError('계산 범위를 확인하세요.')
            inp=project(c,idx,d,require_selection=True,scope=scope)
            result=(evaluate_labor_scope if scope=='labor' else evaluate_direct_cost)(c,inp)
            response=summarize(result,inp)
            response['standard_application']=application
            if application['status']=='applicable' and (result.get('final_cost') or {}).get('total_krw') is not None:
                response['review_receipt']=server.full_review_receipt('preview',inp,result,d.get('design_id'))
            return js(response)
        if path=='/api/approve-full-cost':
            d=data['draft'];_,idx=source_registry.version_paths(server,c,d.get('document_hash',PDF_HASH))
            inp=project(c,idx,d,require_selection=True)
            result=evaluate_direct_cost(c,inp)
            if (result.get('final_cost') or {}).get('stage')=='provisional':
                return js({'error':PROVISIONAL_NOT_APPROVABLE},409)
            if ((result.get('final_cost') or {}).get('total_krw') is None
                or not server.matches_full_review(data.get('review_receipt'),'preview',inp,result,d.get('design_id'))):
                return js({'error':FULL_REVIEW_REQUIRED},409)
            return js({'approval_receipt':server.full_review_receipt('approved',inp,result,d.get('design_id'))})
        if path=='/api/drafts':return js({'drafts':list_drafts(c)})
        if path=='/api/save':
            d=pin_wage(c,data['draft']); digest=d.get('document_hash',PDF_HASH)
            application=source_registry.standard_application(c,d)
            source_registry.version_paths(server,c,digest)
            prior=load_draft(c,data['draft_id']) if data.get('draft_id') else None
            if prior and prior.get('document_hash',PDF_HASH)!=digest:raise ValueError('다른 원문 버전으로 변경한 설계는 별도 초안으로 저장하세요.')
            if d.get('final_cost') and (application['status']!='applicable' or prior and
                    (prior['design_date'],prior.get('standard_application_mode','design'))!=(d['design_date'],application['mode'])):
                d={**d,'final_cost':{**d['final_cost'],'confirmed':False,'pps_scope_confirmed':False}}
            return js({'draft_id':save_draft(c,data.get('draft_id'),d),'wage_version_id':d.get('wage_version_id')})
        if path=='/api/load':return js({'draft':load_draft(c,data.get('draft_id'))})
        if path=='/api/export':
            mode=output_mode(data.get('mode',EDITABLE))
            d=data['draft'];_,idx=source_registry.version_paths(server,c,d.get('document_hash',PDF_HASH))
            scope = data.get('scope','direct')
            if scope not in ('labor','direct','full','provisional'):
                raise ValueError('Excel 출력 범위를 선택하세요.')
            inp=project(c,idx,d,require_selection=True,scope=scope)
            if scope == 'direct':
                inp.pop('final_cost', None)
            r=(evaluate_labor_scope if scope=='labor' else evaluate_direct_cost)(c,inp)
            stage=(r.get('final_cost') or {}).get('stage')
            if scope=='provisional' and stage!='provisional':
                return js({'error':'잠정 검토 단계로 계산한 설계만 잠정 검토용 Excel로 출력할 수 있습니다.'},409)
            if scope=='full' and stage=='provisional':
                return js({'error':PROVISIONAL_NOT_APPROVABLE},409)
            if scope == 'full' and ((r.get('final_cost') or {}).get('total_krw') is None
                or not server.matches_full_review(data.get('approval_receipt'),'approved',inp,r,d.get('design_id'))):
                return js({'error':FULL_REVIEW_REQUIRED},409)
            pending=r['direct_labor_krw' if scope=='labor' else 'direct_construction_total_krw'] is None
            if pending and scope!='provisional' and data.get('allow_pending') is not True:return js({'error':'미확정 항목이 있습니다. 미확정 검토용 Excel로만 출력할 수 있습니다.'},409)
            if data.get('draft_id'):
                saved=load_draft(c,data['draft_id'])
                if not d.get('design_id') or saved.get('design_id')!=d['design_id']:
                    raise ValueError('같은 설계의 초안을 저장한 뒤 다시 출력하세요.')
            inp['standard_application']=application
            inp['draft_id']=data.get('draft_id')
            inp['design_id']=d.get('design_id')
            rid,_=save_run(c,inp,result=r);folder=server.data/'outputs';folder.mkdir(exist_ok=True)
            suffix=('_labor_pending' if pending else '_labor') if scope=='labor' else ('_provisional' if scope=='provisional' else '_pending' if pending else '_design' if scope=='full' and stage=='design' else '_full' if scope=='full' else '_test')
            fn=f'estimate_run_{rid:06d}{suffix}.xlsx';out=folder/fn
            export_run(c,rid,out,mode);return binary(out.read_bytes(),mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',filename=fn)
        if path=='/api/source':
            page=data.get('page')
            digest=data.get('document_hash',PDF_HASH)
            if 'candidate_id' in data:
                row, pdf, _=source_registry.candidate_paths(server,c,data['candidate_id']);digest=row['sha256']
            else:pdf,_=source_registry.version_paths(server,c,digest)
            from standard_rules import open_registered
            with open_registered(pdf,digest) as doc:
                if type(page) is not int or not 1<=page<=len(doc):raise ValueError('PDF 페이지 범위 오류')
                png=doc[page-1].get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False).tobytes('png')
            return binary(png,mime='image/png')
        handled=ui_manage.handle(server,c,path,data)
        if handled:return js(handled[1]) if handled[0]=='json' else binary(*handled[1:])
        return js({'error':'not found'},404)


def isolated_data_problem(data_dir,default_dir):
    """A real-AI trial never runs on an operating data folder."""
    chosen=Path(data_dir).resolve()
    for directory in (default_dir, BASE/'private'/'runtime', BASE/'preview-data', BASE.parent/'data'):
        operating=Path(directory).resolve()
        if chosen==operating or operating in chosen.parents or chosen in operating.parents:
            return '외부 AI는 운영 자료와 다른 독립 시험 폴더에서만 실행할 수 있습니다.'
    return None


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--pdf',type=Path,required=True);p.add_argument('--data-dir',type=Path,default=Path(os.getenv('LOCALAPPDATA') or Path.home()/'.local/share')/'EstimateWizard');p.add_argument('--port',type=int,default=8765);p.add_argument('--no-browser',action='store_true');p.add_argument('--enable-reviewed-ai', action='store_true', help='Legacy option; optional AI is available by default')
    p.add_argument('--disable-external-ai', action='store_true', help='Disable external AI by local policy')
    p.add_argument('--ai-daily-limit', type=int, default=100, help='전체 제공자 합산 일일 호출 상한(1~100)')
    a=p.parse_args()
    if not a.pdf.is_file():p.error('원문 PDF를 찾을 수 없습니다. --pdf 경로를 확인하세요.')
    if not 0<=a.port<=65535:p.error('--port는 0~65535 범위의 포트여야 합니다.')
    if not 1 <= a.ai_daily_limit <= 100:p.error('--ai-daily-limit must be between 1 and 100')
    try:s=LocalServer(('127.0.0.1',a.port),a.pdf,a.data_dir)
    except OSError as ex:
        if getattr(ex,'winerror',None) in (10013,10048) or ex.errno==EADDRINUSE:
            p.error(f'포트 {a.port}가 이미 사용 중이거나 접근이 제한됐습니다. --port 8766 또는 --port 0으로 실행하세요.')
        p.error(f'서버 또는 자료 폴더를 열 수 없습니다. {ex}')
    except ValueError as ex:p.error(str(ex))
    s.allow_ai=not a.disable_external_ai;s.ai_daily_limit=a.ai_daily_limit
    if s.allow_ai:print('AI OFF at startup. Optional session API key and explicit request approval in AI settings.',flush=True)
    print('READY '+s.url,flush=True);print('Local data folder:',s.data,flush=True)
    if not a.no_browser:threading.Thread(target=webbrowser.open,args=(s.url,),daemon=True).start()
    try:s.serve_forever()
    except KeyboardInterrupt:pass
    finally:s.server_close()
if __name__=='__main__':main()
