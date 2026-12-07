"""TASK-006A: screen endpoints for reviewed rules, wage versions, price candidates and saved runs.

Every write goes through the existing validated functions. Nothing here approves, selects, downloads or
calls an external AI by itself: a named person triggers each registration and selection from the screen.
"""
from __future__ import annotations
import base64, hashlib, json, re, sqlite3, uuid, zipfile
from contextlib import closing
from dataclasses import asdict
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
import fitz
import price_candidates as prices
import wage_collect
from ai_assist import repository as ai_repo
from ai_assist.provider import Provider, ERROR_KINDS
from ai_assist.runner import AIAssistant, AIConfig
from ai_assist.exaone import ExaoneProvider, MODEL
from ai_assist.gemini import HOST as GEMINI_HOST, GeminiProvider, MODELS as GEMINI_MODELS, VERIFIED as GEMINI_VERIFIED, urllib_transport
from ai_assist.evidence import EXTRACTOR_VERSION
from rule_author import editor, source_definition
from db_engine import PDF_HASH, ambiguous_scaffold, dumps, named_scaffold_kind, pilot_work_name, scaffold_scope_hold
from excel_export import EDITABLE, export_run, output_mode
from labor_engine import read_version
from standard_rules import (approve, by_id, diff_rules, list_rules, lookup, migrate as migrate_tables,
                            preview, require, scope_problems, sha)
from ui_controller import FACILITY_SCOPE, candidates, route, work_guidance
from standard_search import REGISTERED as PILOT_STANDARDS

SPEC_DIR = Path(__file__).resolve().parent / 'standard_specs'
UPLOAD_PATHS = ('/api/wage-stage', '/api/price-import', '/api/source-register')  # only these accept a body larger than the usual limit
MAX_UPLOAD = 20_000_000
MAX_FILE = 12_000_000


def migrate(path):
    """Tables used by these screens, added together after one backup of an existing database."""
    have = set()
    if Path(path).exists():
        with closing(sqlite3.connect(path)) as c:
            have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = [m for m in ('price_candidates', 'wage_reviews', 'ai_runs') if m not in have]
    return migrate_tables(path, missing[0], prices.SCHEMA + wage_collect.REVIEW_SCHEMA + ai_repo.SCHEMA) if missing else None


class LocalOnlyProvider(Provider):
    """The screens use the assistant for local checks only; sending is not possible through this object."""
    name = 'local-only'
    model = MODEL

    def send(self, request):
        raise RuntimeError('이 화면에서는 외부 AI를 호출하지 않습니다.')


def keep_raw(provider, folder):
    """Store each provider result before parsing, so a failed or truncated reply can be examined offline.
    The result object never contains the key (the provider redacts errors and rejects a reply echoing it)."""
    send = provider.send

    def recorded(request):
        result = send(request)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f'response_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}.json').open('x', encoding='utf-8') as f:
            json.dump(asdict(result), f, ensure_ascii=False, indent=1)
        return result
    provider.send = recorded
    return provider


# ---------------------------------------------------------------- AI provider settings (TASK-009)

PROVIDERS = {'none': 'AI 미사용(로컬 기능만)', 'gemini': 'Google Gemini(주력)', 'exaone': 'LG EXAONE(예비 · 텍스트 분석 전용)'}
DEFAULT_GEMINI = 'gemini-3.5-flash-lite'
DAILY = {'gemini': 100, 'exaone': 1}  # D53 daily cap; EXAONE keeps its trial cap of one request per day
TIMEOUT = {'gemini': 180.0, 'exaone': 900.0}
# TASK-011F-2: reasoning effort and output cap per provider. EXAONE was high/16384 until the 2026-12-01 live trial got no byte
# within 900 s; low/8192 is the next trial candidate, not yet verified. The body changes, so earlier approval hashes do not apply.
GENERATION = {'exaone': {'effort': 'low', 'max_tokens': 8192}}
DEFAULT_GENERATION = {'effort': 'high', 'max_tokens': 16384}
KEY_RE = re.compile(r'[\x21-\x7e]{10,200}')


def ai_choice(server):
    """Session-only settings. Keys live in this dict in memory and are never written, logged or returned."""
    s = getattr(server, 'ai_settings', None)
    if s is None:
        allowed = getattr(server, 'allow_ai', False)
        s = server.ai_settings = {'provider': 'exaone' if allowed and getattr(server, 'ai_key', '') else 'none',
                                  'model': DEFAULT_GEMINI, 'keys': {}, 'connection': None,
                                  'connection_id': uuid.uuid4().hex}
    return s


def make_provider(server):
    s = ai_choice(server)
    if not getattr(server, 'allow_ai', False) or s['provider'] == 'none' or not (s['keys'].get(s['provider']) or (s['provider']=='exaone' and getattr(server,'ai_key',''))):
        return LocalOnlyProvider()
    if s['provider'] == 'gemini':
        key = s['keys'].get('gemini', '')
        provider = GeminiProvider(s['model'], key_source=lambda: key, timeout=TIMEOUT['gemini'],
                                  transport=getattr(server, 'ai_transport', None) or urllib_transport, max_calls=DAILY['gemini'])
    else:
        key = s['keys'].get('exaone') or getattr(server, 'ai_key', '')
        provider = ExaoneProvider(key_source=lambda: key)
    return keep_raw(provider, server.data / 'ai_responses')


def assistant(server):
    with server.ai_settings_lock:
        if server.ai is None:
            provider = make_provider(server)
            enabled = provider.name in DAILY
            server.ai = AIAssistant(server.db, server.index, server.pdf, provider,
                                    AIConfig(enabled=enabled, schema_mode='json_schema', **GENERATION.get(provider.name, DEFAULT_GENERATION),
                                             daily_limit=min(DAILY.get(provider.name, 1), server.ai_daily_limit),
                                             total_daily_limit=server.ai_daily_limit, wire_approval=enabled, public_task_only=True,
                                             structured_evidence=not getattr(server, 'ai_key', ''),
                                             reference_evidence=not getattr(server, 'ai_key', ''),
                                             semantic_evidence=not getattr(server, 'ai_key', ''),
                                             compact_evidence=not getattr(server, 'ai_key', ''),
                                             read_timeout=TIMEOUT.get(provider.name, 900.0)), send_gate=server.ai_send_gate)
        return server.ai


def connection_request(settings):
    model = settings['model']
    return {'job_id': settings['connection_id'], 'model': model, 'url': GEMINI_HOST + model,
            'request_sha256': GeminiProvider.wire('GET', model, None)[1]}


def ai_state(server):
    s = ai_choice(server)
    return {'external_allowed': getattr(server, 'allow_ai', False), 'active': bool(getattr(server,'allow_ai',False) and s['provider'] != 'none' and s['keys'].get(s['provider'])), 'provider': s['provider'], 'providers': PROVIDERS,
            'model': s['model'], 'exaone_model': MODEL, 'keys_set': {k: bool(s['keys'].get(k)) for k in ('gemini', 'exaone')},
            'models': [{'id': m, 'verified': GEMINI_VERIFIED.get(m), 'thinking': list(t)} for m, t in GEMINI_MODELS.items()],
            'connection': s['connection'], 'connection_request': connection_request(s) if s['provider'] == 'gemini' else None,
            'image_reading': s['provider'] == 'gemini', 'daily_limit': min(DAILY.get(s['provider'], 0), server.ai_daily_limit),
            'timeout_s': TIMEOUT.get(s['provider']),
            'provider_details': {p: {'image_reading': p == 'gemini',
                                     'daily_limit': min(DAILY.get(p, 0), server.ai_daily_limit),
                                     'timeout_s': TIMEOUT.get(p)} for p in PROVIDERS},
            'total_daily_limit': server.ai_daily_limit}


def ai_settings(server, data):
    require(not getattr(server, 'ai_key', ''), '이전 1회 시험에서는 제공자·모델·키를 바꿀 수 없습니다.')
    s = ai_choice(server)
    provider, model = data.get('provider', s['provider']), data.get('model', s['model'])
    require(provider in PROVIDERS, 'AI 제공자 값 오류')
    require(model in GEMINI_MODELS, '확인한 Gemini 모델 ID만 선택할 수 있습니다.')
    require(provider == 'none' or getattr(server, 'allow_ai', False),
            '기관 정책에 의해 외부 AI가 차단되어 있습니다.')
    changed = (provider, model) != (s['provider'], s['model'])
    if data.get('key') is not None:
        require(getattr(server, 'allow_ai', False), '기관 정책에 의해 외부 AI 키 등록이 차단되어 있습니다.')
        slot, key = data.get('key_for'), data['key'] if isinstance(data['key'], str) else ''
        require(slot in ('gemini', 'exaone'), '키를 넣을 제공자를 선택하세요.')
        require(KEY_RE.fullmatch(key.strip() or '-') is not None, 'API 키 형식을 확인하세요(공백 없는 10~200자).')
        s['keys'][slot], changed = key.strip(), True
        if provider == 'none': provider = slot
    if data.get('clear_key') in ('gemini', 'exaone'):
        s['keys'].pop(data['clear_key'], None)
        if provider == data['clear_key']: provider = 'none'
        changed = True
    if changed:  # a new provider, model or key: earlier previews and approvals are discarded
        if server.ai is not None:
            server.ai.invalidate()
        s['provider'], s['model'], s['connection'] = provider, model, None
        s['connection_id'] = uuid.uuid4().hex
        server.ai = None
        getattr(server, 'verify_jobs', {}).clear()
    return ai_state(server)


class external_call:
    """The session's outbound slot survives changes to provider, model and key."""
    def __init__(self, server):
        self.lock = server.ai_send_gate.lock

    def __enter__(self):
        require(self.lock.acquire(blocking=False), '다른 외부 AI 요청이 진행 중입니다. 끝난 뒤 다시 시도하세요.')

    def __exit__(self, *exc):
        self.lock.release()


def ai_repo_connect(server):
    from material_engine import connect
    c = connect(server.db)
    ai_repo.init(c)
    return c


def reserve_gemini(server, con, model, digest, purpose, payload_chars=0, schema_mode='none', document_hash=PDF_HASH):
    run, reason = ai_repo.reserve_run(con, {'provider': 'gemini', 'model': model, 'prompt_version': purpose,
                                          'schema_mode': schema_mode, 'cache_key': digest, 'document_hash': document_hash,
                                          'payload_sha256': digest, 'payload_chars': payload_chars},
                                      DAILY['gemini'], server.ai_daily_limit)
    require(not reason, '오늘 호출 상한에 도달했습니다.')
    return run


def ai_connect(server, data):
    """Run only the model lookup approved on the settings screen."""
    with external_call(server), closing(ai_repo_connect(server)) as con:
        with server.ai_settings_lock:
            s = ai_choice(server)
            require(s['provider'] == 'gemini', '모델 조회는 Gemini에서만 지원합니다.')
            require(getattr(server, 'allow_ai', False), '외부 AI가 꺼져 있습니다.')
            request = connection_request(s)
            require(data.get('job_id') == request['job_id'] and data.get('confirm_sha256') == request['request_sha256'],
                    '모델 조회 승인이 없거나 만료됐습니다. AI 설정 화면을 새로고침하세요.')
            provider = make_provider(server)
            require(provider.name == 'gemini' and provider.key(), 'Gemini API 키를 먼저 입력하세요.')
            run = reserve_gemini(server, con, provider.model, request['request_sha256'], 'connection-test')
            next_id = s['connection_id'] = uuid.uuid4().hex
            provider.approved = {'connect': request['request_sha256']}
            server.ai_send_gate.start()
        r = provider.get_model()
        ai_repo.finish_run(con, run, r, r.error_kind, [r.error_kind] if r.error_kind else [])
        with server.ai_settings_lock:
            if s['connection_id'] == next_id:
                s['connection'] = {'ok': r.ok, 'checked_at': datetime.now().isoformat(timespec='seconds'), 'model': provider.model,
                                   'error_kind': r.error_kind, 'http_status': r.http_status, 'elapsed_s': r.elapsed_s,
                                   'message': ERROR_KINDS.get(r.error_kind, r.error_kind) if r.error_kind else '모델 조회 성공',
                                   'note': '모델 조회와 인증만 확인했습니다. 생성 요청의 성공은 실제 분석 전송 결과로 판단합니다.'}
            return ai_state(server)


# ---------------------------------------------------------------- registered rules

def latest_rules(con, document_hash=PDF_HASH):
    return [lookup(con, document_hash, key) for key in sorted({r['rule_key'] for r in list_rules(con, document_hash)})]


def stale_base(con, payload):
    base = payload['base_rule']
    if not base:
        return False
    current = lookup(con, payload['document_hash'], base['rule_key'])
    return not current or current[0]['rule_id'] != base['rule_id'] or current[1].get('extractor') != EXTRACTOR_VERSION


def summary(con, row, p):
    return {'rule_id': row['rule_id'], 'rule_key': row['rule_key'], 'revision': row['revision'], 'code': p['code'],
            'title': p['title'], 'division': p['division'], 'chapter': p['chapter'], 'page': p['page'], 'pages': p['pages'],
            'calculation_type': p['calculation_type'], 'phases': p['phases'], 'quantity_unit': p['quantity']['unit'],
            'selectors': [{'label': s['label'], 'values': s['values']} for s in p['selectors']],
            'conditions': [{'label': c['label'], 'required': c['required']} for c in p['conditions']],
            'scope': definition_scope(p.get('definition',{}), (p['base_rule'] or {}).get('title')),
            'removal_label': removal_label((p['base_rule'] or {}).get('code'), (p['base_rule'] or {}).get('ratio_category')) if p['code']=='4-1-7' else None,
            'base_rule_id': (p['base_rule'] or {}).get('rule_id'),
            'base_code': (p['base_rule'] or {}).get('code'), 'stale_base': stale_base(con, p),
            'stale_excerpt': p.get('extractor') != EXTRACTOR_VERSION,
            'reviewer': row['reviewer'], 'reviewed_at': row['reviewed_at'], 'document_hash': row['document_hash'],
            'payload_sha256': row['payload_sha256']}


def dependents(con, rule_key):
    """Removal rules built on this rule key, and whether each must be reviewed again."""
    return [{'rule_id': row['rule_id'], 'title': p['title'], 'base_rule_id': p['base_rule']['rule_id'],
             'needs_review': stale_base(con, p)}
            for row, p in latest_rules(con) if p['base_rule'] and p['base_rule']['rule_key'] == rule_key]


def spec_files():
    return {p.name: p for p in sorted(SPEC_DIR.glob('*.json'))}


def removal_label(code, category=None):
    if code in ('13-3-1','parts'):
        return '플랜트 부속품 보온재 철거 · 13-3-1 개당 × 4-1-7 보온재'
    if code == '13-1-3':
        return f'플랜트 밸브 철거 · {category} (기준 13-1-3)'
    target = {'5-1-1':'일반밸브', '5-1-2':'감압밸브장치', '5-3-1':'신축이음',
              '4-1-1':'펌프', '1-5-1':'PVC 배관 (접착)', '1-5-2':'PVC 배관 (고무링·캡조임)',
              '1-5-3':'고강도 PVC 배관'}.get(code)
    return f'{target} 철거 — 기준 설치품 {code}' if target else None


def definition_scope(spec, base_title=None):
    from standard_pipe_layout import PROFILES
    actual = []
    if spec.get('row_scope'):
        actual.append('원문 구경 행 ' + ' · '.join(spec['row_scope']) + ' mm')
    if spec.get('base_rule'):
        actual.append(f"기준 설치품 {base_title or spec['base_rule']}")
        if spec.get('specific_removal'):
            actual.append(f"{spec['ratio_category']} · 재사용 검토, 비재사용은 개별 해체품 우선")
        elif spec.get('ratio_category'):
            actual.append(f"{spec['ratio_category']} · 재사용 여부와 개별 해체품을 확인")
        else:
            actual.append('지정 설치품의 재사용 미고려 해체')
    if scope := spec.get('plant_pipe_scope'):
        actual.append(f"KS D3562 SCH#40 · {scope['first_mm']}~{scope['last_mm']} mm · 옥내·옥외")
    insulation = {'pipe':'관 보온 · 표의 구경·두께 행', 'parts':'이음쇠·행거·밸브·플랜지 보온',
                  'pipe_91':'관 보온 · 91 mm 이상 [주]⑨ 공식'}
    if spec.get('plant_insulation') in insulation:
        actual.append(insulation[spec['plant_insulation']])
    if spec.get('manual_pipe_crew') and spec.get('code') in PROFILES:
        actual.append(PROFILES[spec['code']][-1])
        if spec['code']=='3-1-1':
            actual.append('기계실 감산 검토' if spec.get('insulation_machine_room') else '일반 구간 · 기계실 제외')
    actual.extend(s['label'] for s in spec.get('selectors',[]) if 'label' in s and not spec.get('row_scope'))
    if spec.get('phase') in ('install','remove','install_remove'):
        actual.append({'install':'설치','remove':'해체','install_remove':'설치·해체 1회'}[spec['phase']])
    return actual


def definition_unit(spec):
    if spec.get('manual_pipe_crew') or spec.get('plant_insulation') in ('pipe','pipe_91'):
        return 'm'
    if spec.get('plant_insulation')=='parts' or spec.get('row_scope') and spec.get('code')=='5-1-1':
        return '개'
    if spec.get('misc_steel'):
        return 't'
    return (spec.get('quantity') or {}).get('unit')


def overview(server, con):
    latest = {row['rule_id'] for row, _ in latest_rules(con)}
    rules = [{**summary(con, *by_id(con, r['rule_id'])), 'latest': r['rule_id'] in latest} for r in list_rules(con, PDF_HASH)]
    with closing(sqlite3.connect(server.index.as_uri() + '?mode=ro', uri=True)) as index:
        require(index.execute('SELECT 1 FROM metadata WHERE hash=?', (PDF_HASH,)).fetchone(), '검색 색인의 원문이 다릅니다.')
        titles = {(page, code): title for page, code, title in index.execute('SELECT page,code,title FROM headings ORDER BY y DESC')}
    specs = []
    definitions = bundled_specs(tuple((name,path,path.stat().st_mtime_ns) for name,path in spec_files().items()))
    base_titles = {f"{s.get('division')}:{s.get('code')}":titles.get((s.get('page'),s.get('code'))) for s in definitions.values()}
    approved = {p.get('spec_sha256'):row['rule_key'] for row,p in latest_rules(con,PDF_HASH) if p.get('extractor')==EXTRACTOR_VERSION}
    for name, spec in definitions.items():
        item = {'name': name, 'state': 'unverified'}
        try:
            item.update(code=spec.get('code'), page=spec.get('page'), division=spec.get('division'),
                        calculation_type=spec.get('calculation_type'), scope=definition_scope(spec,base_titles.get(spec.get('base_rule'))),
                        approved_rule=approved.get(sha(spec)))
            item['title'] = titles.get((item['page'], item['code']))
            if 'dash_not_counted' in spec and not spec['dash_not_counted']:
                item.update(state='verify_failed',reason='소구경 행의 보통인부 값이 원문에 대시로 표시됩니다. 미계상 해석의 별도 원문 근거 확인이 필요합니다.')
            elif 'plant_pipe_scope' in spec:
                item['reason'] = '플랜트 배관 원문 매핑 검토·승인이 선행되어야 합니다.'
            elif spec.get('base_rule') and not lookup(con,PDF_HASH,spec['base_rule']):
                item['reason']='연결할 기준 설치 규칙을 먼저 검토·등록해야 합니다.'
        except (ValueError, AttributeError, TypeError) as ex:
            item.update(state='verify_failed', reason=str(ex))
        specs.append(item)
    return {'rules': rules, 'specs': specs, 'document_hash': PDF_HASH}


def load_spec(data, con=None):
    if data.get('recheck_rule_id') is not None:
        rid = data['recheck_rule_id']
        require(isinstance(rid, str) and len(rid) <= 400, '재검토할 규칙 개정을 확인하세요.')
        found = by_id(con, rid)
        require(found and found[1]['document_hash'] == PDF_HASH, '현재 기준 원문의 등록 규칙을 선택하세요.')
        row, old = found
        newest = lookup(con, PDF_HASH, row['rule_key'])
        require(newest and newest[0]['rule_id'] == rid, '같은 규칙의 최신 개정부터 재검토하세요.')
        spec = old.get('definition')
        if spec is None:
            for file in spec_files().values():
                candidate = json.loads(file.read_text(encoding='utf-8-sig'))
                if sha(candidate) == old['spec_sha256']:
                    spec = candidate
                    break
        require(spec is not None and sha(spec) == old['spec_sha256'],
                '이전 개정의 정의 파일을 찾을 수 없습니다. 사용한 원래 정의 JSON을 선택해 재검증하세요.')
        return spec
    if data.get('spec_name') is not None:
        files = spec_files()
        require(data['spec_name'] in files, '목록에 없는 규칙 정의 파일입니다.')
        return json.loads(files[data['spec_name']].read_text(encoding='utf-8-sig'))
    text = data.get('spec_text')
    require(isinstance(text, str) and 0 < len(text) <= 200_000, '검토할 규칙 정의 파일을 선택하세요.')
    spec = json.loads(text.lstrip(chr(0xFEFF)))
    require(isinstance(spec, dict), '규칙 정의는 객체여야 합니다.')
    return spec


def verify(server, con, data):
    """Rebuild a rule from the registered PDF for human review. A failure is a result with its reason."""
    try:
        spec = load_spec(data, con)
        payload, digest = preview(con, server.pdf, server.index, spec)
        ai_evidence = {}
        draft_id = data.get('draft_id')
        if draft_id is not None:
            model = source_definition(assistant(server), con, spec['page'], spec['code'], draft_id)
            required = model['spec']
            require(spec['calculation_type'] == required['calculation_type'] and spec['table'] == required['table']
                    and spec['division'] == required['division'], 'AI가 검증한 부문·표·계산 유형과 다릅니다.')
            if model['analysis'].get('source_locked'):
                require(spec.get('conditions') == required['conditions'] and spec.get('notes') == required['notes']
                        and spec.get('roles') == required['roles'] and spec.get('phase') == required['phase']
                        and spec.get('row_scope') == required.get('row_scope')
                        and not spec.get('adjustments'),
                        '원문에 연결한 적용 조건·직종·구분 또는 주석 처리를 변경했습니다. 원문으로 직접 작성하세요.')
            for condition in required['conditions']:
                require(any(set(condition['notes']) <= set(q['notes']) for q in spec.get('conditions', [])),
                        '원문 적용 조건에 대응하는 질문이 누락되었습니다.')
            parsed = model['analysis']
            ids = {eid for field in ('candidate_judgments', 'conditions', 'questions', 'rules') for x in parsed[field]
                   for eid in x['evidence_ids'] + [v['evidence_id'] for v in x.get('values', [])]}
            pages = ai_repo.draft(con, draft_id)['payload']['section_pages']
            ai_evidence = ai_repo.evidence_lookup(con, PDF_HASH, ids, pages, EXTRACTOR_VERSION)
            require(set(ai_evidence) == ids, 'AI가 인용한 원문을 모두 다시 확인할 수 없습니다.')
    except KeyError as ex:
        return {'ok': False, 'reason': f'규칙 정의에 필요한 항목이 없거나 원문과 맞지 않습니다: {ex}'}
    except (ValueError, TypeError, AttributeError, IndexError) as ex:
        return {'ok': False, 'reason': str(ex) or type(ex).__name__}
    found = lookup(con, PDF_HASH, payload['rule_key'])
    old = found[1] if found else {}
    prior_refs = old.get('evidence', {})
    changed = [{'id': eid, 'before': prior_refs.get(eid), 'after': payload['evidence'].get(eid)}
               for eid in sorted(prior_refs.keys() | payload['evidence'].keys())
               if prior_refs.get(eid) != payload['evidence'].get(eid)] if found else []
    return {'ok': True, 'sha256': digest, 'payload': payload, 'ai_evidence': ai_evidence, 'changed_evidence': changed,
            'latest': summary(con, *found) if found else None,
            'same_as_latest': bool(found and found[0]['payload_sha256'] == digest),
            'differences': diff_rules(found[1], payload) if found else [],
            'dependents': dependents(con, payload['rule_key'])}


def register_rule(server, con, data):
    require(data.get('source_confirmed') is True, '원문 PDF와 직접 대조했다는 확인이 필요합니다.')
    reviewer, checked = data.get('reviewer'), data.get('checked_ids')
    require(isinstance(reviewer, str) and reviewer.strip() and len(reviewer) <= 100, '검토자 이름이 필요합니다.')
    require(isinstance(checked, list) and all(isinstance(x, str) for x in checked), '확인한 근거 목록 형식 오류')
    spec = load_spec(data, con)
    draft_id = data.get('draft_id')
    if draft_id is not None:
        review = verify(server, con, data)
        require(review['ok'] and data.get('confirm_sha256') == review['sha256'], '검증한 규칙 내용을 다시 확인하세요.')
        require(set(checked) == set(review['ai_evidence']) | set(review['payload']['evidence']), '확인하지 않은 AI 또는 규칙 근거가 있습니다.')
        if ai_repo.draft_state(con, draft_id) != 'reviewed_verified':
            assistant(server).review(draft_id, reviewer, 'approved', checked, data.get('note') or '')
    rule_id = approve(con, server.pdf, server.index, spec, reviewer, checked, data.get('confirm_sha256'), ai_draft_id=draft_id,
                      note=str(data.get('note') or '')[:500])
    row, payload = by_id(con, rule_id)
    return {'rule': summary(con, row, payload), 'dependents': dependents(con, payload['rule_key'])}


def ai_records(con, code, validator_version, page=None):
    """Stored AI analyses for one standard, newest first, so a result and its failure reasons survive a reload or a
    restart. Read-only: a failed draft is shown, never turned into a rule. Runs that failed before a draft existed
    are listed too (they carry no standard code)."""
    ai_repo.init(con)
    from ai_assist.recommendation import VERSION as RECOMMENDATION_VERSION
    out = []
    for r in con.execute('SELECT * FROM ai_runs WHERE prompt_version IS NOT ? ORDER BY run_id DESC LIMIT 20',
                         (RECOMMENDATION_VERSION,)).fetchall():
        r = dict(r)
        draft = ai_repo.draft(con, r['draft_id']) if r['draft_id'] else None
        if draft and (code not in draft['payload'].get('codes', []) or
                      page is not None and draft['payload']['section_pages'].get(code) != page):
            continue
        v = ai_repo.latest_validation(con, r['draft_id']) if draft else None
        parsed = draft['payload'].get('parsed') if draft else None
        ids = {i for k in ('candidate_judgments', 'conditions', 'questions', 'rules') for x in (parsed or {}).get(k, [])
               for i in x['evidence_ids'] + [y['evidence_id'] for y in x.get('values', [])]}
        found = ai_repo.evidence_lookup(con, PDF_HASH, ids, draft['payload'].get('section_pages', {}), EXTRACTOR_VERSION) if draft else {}
        status = v['status'] if v else r['status']
        current = bool(v and status == 'review_required' and v['validator_version'] == validator_version)
        usable = bool(current and any(j['code'] == code and j['fit'] in ('적합', '조건부') and j['evidence_ids']
                                      for j in parsed['candidate_judgments']) and
                      any(r['code'] == code and r['kind'] == 'per_unit' for r in parsed['rules']))
        label = ai_repo.STATES.get(status, status)
        if status == 'review_required' and not usable:
            label = '비교 후보 · 참고 기록' if current else '이전 검증 결과 · 재검증 필요'
        out.append({'run_id': r['run_id'], 'created_at': r['created_at'], 'provider': r['provider'], 'model': r['model'],
                    'prompt_version': r['prompt_version'], 'status': status,
                    'state_label': label, 'error_kind': r['error_kind'],
                    'error_label': ERROR_KINDS.get(r['error_kind']) if r['error_kind'] else None,
                    'http_status': r['http_status'], 'finish_reason': r['finish_reason'], 'elapsed_s': r['elapsed_s'],
                    'usage': json.loads(r['usage_json'] or '{}'), 'problems': json.loads(r['problems_json'] or 'null'),
                    'findings': v['findings'] if v else [], 'draft_id': r['draft_id'], 'usable': usable,
                    'analysis': parsed,
                    'evidence': {i: e.get('text') or f"{' > '.join(e.get('row_path') or [])} {' > '.join(e.get('col_path') or [])} = {e.get('value')} {e.get('unit') or ''}"
                                 for i, e in found.items()}})
    return {'records': out}


def annotate(found, registered_rules, document_hash=PDF_HASH):
    """Mark search candidates that have a reviewed rule registered for that very standard and page."""
    registered = {}
    for row, p in registered_rules:
        registered.setdefault((p['page'], p['code']), []).append(row['rule_key'])
    for c in found:
        key = c['page'], c['code']
        c['registered_rules'] = registered.get(key, [])
        if document_hash == PDF_HASH and key in PILOT_STANDARDS:
            c['pilot'] = PILOT_STANDARDS[key]
    return found


@lru_cache(maxsize=1)
def bundled_specs(files):
    specs = {}
    for name, path, _ in files:
        try:
            spec = json.loads(path.read_text(encoding='utf-8-sig'))
            if isinstance(spec, dict):
                specs[name] = spec
        except (OSError, ValueError):
            continue
    return specs


def bundled_options(found, registered_rules):
    pages = {(row['page'], row['code']): row['title'] for row in found}
    registered = {row['rule_key']: payload for row, payload in registered_rules}
    approved_definitions = {p['spec_sha256'] for p in registered.values()
                            if p.get('extractor') == EXTRACTOR_VERSION and p.get('spec_sha256')}
    specs = bundled_specs(tuple((name,path,path.stat().st_mtime_ns) for name,path in spec_files().items()))
    output = []
    for name, spec in specs.items():
        key = spec.get('page'), spec.get('code')
        if key not in pages or sha(spec) in approved_definitions:
            continue
        base = spec.get('base_rule')
        prerequisite = None
        needs_base = base and (base not in registered or registered[base].get('extractor') != EXTRACTOR_VERSION)
        if needs_base:
            prerequisite = next((n for n, s in specs.items()
                                 if (f"{s.get('division')}:{s.get('code')}" + (':' + s['plant_insulation'] if s.get('plant_insulation') else '')) == base and not s.get('base_rule')
                                 and 'dash_not_counted' not in s), None)
        output.append({'name': name, 'title': pages[key], 'page': key[0], 'code': key[1],
                       'removal_label': removal_label(base.split(':')[-1], spec.get('ratio_category')) if base and key[1]=='4-1-7' else None,
                       'base': base if needs_base else None, 'base_code': base.split(':')[1] if base else None,
                       'prerequisite': prerequisite, 'plant_mapping': spec.get('plant_pipe_scope'),
                       'scope':definition_scope(spec), 'blocked':'dash_not_counted' in spec and not spec['dash_not_counted']})
    return output


def rule_options(con, name, found, document_hash, registered_rules):
    """Latest registered rules with their scope, related ones first. None is preselected."""
    pages = {(c['page'], c['code']) for c in found}
    out = []
    for row, p in registered_rules:
        base = lookup(con, document_hash, p['base_rule']['rule_key']) if p['base_rule'] else None
        related = (p['page'], p['code']) in pages or bool(base and (base[1]['page'], base[1]['code']) in pages)
        out.append({**summary(con, row, p), 'related': related, 'scope_notes': scope_problems(name, p, p['phases'])})
    return sorted(out, key=lambda r: (not r['related'], r['rule_key']))


@lru_cache(maxsize=16)
def general_excerpts(pdf, digest, pages):
    """Read the actual named subsections from the approved, hash-checked PDF."""
    from standard_rules import open_registered
    definitions = {
        'basis':(79,'1-4-1','적용기준',None,None),
        'overlap':(80,'1-4-2','할증의 중복가산요령',None,'1-4-3'),
        'security':(80,'1-4-3','작업지연',None,'2. 열차의 운행빈도'),
        'height':(84,'1-4-5','위험','1. 고소작업','2. 교량상 작업'),
        'time':(85,'1-4-6','작업제한','1. 작업시간 제한','2. 폭염시 휴게시간 할증'),
        'night':(85,'1-4-7','작업환경','1. 야간',None),
        'special':(86,'1-4-7','작업환경','2. 특수작업','3. 기타'),
        'environment':(86,'1-4-7','작업환경','3. 기타',None),
    }
    out={}
    with open_registered(pdf,digest) as doc:
        for key,(base,code,title,start,end) in definitions.items():
            page=dict(pages).get(base)
            if not page:continue
            raw=doc[page-1].get_text()
            anchor=start or f'{code} {title}'
            if anchor not in raw or end and end not in raw.partition(anchor)[2]:continue
            selected=anchor+raw.partition(anchor)[2]
            if end:selected=selected.partition(end)[0]
            out[key]={'document_hash':digest,'division':'공통부문','code':code,'title':title,
                      'excerpts':[{'page':page,'text':selected.strip(),'location':anchor}]}
    return out


@lru_cache(maxsize=12)
def pilot_sections(pdf,index,digest,page,code):
    from ai_assist.evidence import build_section
    from standard_rules import open_registered
    with open_registered(pdf,digest) as doc, closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as idx:
        section,evidence=build_section(doc,idx,digest,page,code)
    return section,{e['evidence_id']:e for e in evidence}


def attach_question_sources(server,con,item,prepared,digest):
    from source_registry import common_policy,version_paths
    pdf,index=version_paths(server,con,digest)
    policy=common_policy(con,digest,'general') if digest!=PDF_HASH else None
    base_pages=(79,80,84,85,86)
    pages=tuple((n,n if digest==PDF_HASH else int(policy['page_map'][str(n)])) for n in base_pages
                if digest==PDF_HASH or policy and str(n) in policy['page_map'])
    if pages:prepared['general_sources']=general_excerpts(pdf,digest,pages)
    result=prepared['result']
    selected=item.get('answers',{}).get('rule_id')
    found=by_id(con,selected) if isinstance(selected,str) and selected and prepared['family']=='registered' else None
    contexts=[]
    if found and found[0]['document_hash']==digest and found[0]['rule_id']==result.get('rule_id'):
        row,payload=found
        contexts.append((payload,payload['evidence'],row['rule_id'],row['revision']))
    elif prepared['family'] in ('scaffold','insulation'):
        for (page,code),family in PILOT_STANDARDS.items():
            if family!=prepared['family'] or result.get('code') not in (None,code):continue
            try:sec,evidence=pilot_sections(pdf,index,digest,page,code)
            except (ValueError,KeyError):continue
            contexts.append(({**sec,'division':next(iter(evidence.values()),{}).get('division')},evidence,None,None))
    for q in prepared['questions']+prepared['answered']:
        if q['key']=='special':
            q['sources']=[prepared['general_sources'][key] for key in ('basis','height','security','time','special','environment','night')
                          if key in prepared.get('general_sources',{})]
            continue
        sources=[]
        for payload,evidence,rule_id,revision in contexts:
            ids=q.get('source_ids',[])
            sample=[evidence[k] for k in ids if k in evidence]
            condition=next((c for c in payload.get('conditions',[]) if c['key']==q['key']),None)
            if condition and ids and len(sample)==len(ids):
                q['reviewed_scope']=condition['required']
            if not ids:
                notes=[e for e in evidence.values() if e['kind']=='note']
                cells=[e for e in evidence.values() if e['kind']=='cell']
                selector=next((s for s in payload.get('selectors',[]) if s['key']==q['key']),None)
                if selector:
                    examples=[]
                    for value in selector['values']:
                        match=next((e for e in cells if value in (e.get('row_path') or [])+(e.get('col_path') or [])),None)
                        if match and match not in examples:examples.append(match)
                    sample=examples[:12]
                elif q['key'].endswith(('_qty','_m2')) or q['key'] in ('quantity_m','height_m','size_mm','diameter_mm','thickness_mm'):
                    sample=notes+cells[:4]
                else:
                    sample=notes
            excerpts=[]
            for e in sample:
                position=' / '.join((e.get('row_path') or [])+(e.get('col_path') or []))
                excerpts.append({'page':e['pdf_page'],'text':e['text'] if e['kind']=='note' else f"{e.get('raw') or e['value']} {e.get('unit') or ''}",
                                 'location':position or '원문 주석','bbox':e.get('bbox') if e['kind']=='cell' else None})
            if not excerpts:
                excerpts=[{'page':payload.get('page',payload.get('start_page')),'text':payload['title'],'location':'품셈 제목 · 직접 연결된 주석·셀 미확인'}]
            sources.append({'document_hash':digest,'division':payload['division'],'code':payload['code'],'title':payload['title'],
                            'rule_id':rule_id,'revision':revision,'excerpts':excerpts})
        if sources:q['sources']=sources


def enrich(server, con, item, prepared, document_hash=PDF_HASH):
    """Add rule choices, pinned-revision differences and local assistant findings to an analysis result."""
    name, answers = item.get('scope_work_name') or item.get('work_name') or '', item.get('answers') or {}
    from material_engine import material_scope
    prepared['material_scope']=material_scope(prepared['result'])
    from standard_search import WORK_TARGETS, compound_coating, work_targets
    from quantity_calc import work_conversion
    from source_registry import version_paths
    from work_intent import SPLIT_MESSAGE, classify, compact, confirmed_phase, pipe_insulation_target, removal_candidate, requires_scope, scope_issue, valve_intent_pending
    scope_answer = answers.get('work_scope')
    if requires_scope(name) and not scope_issue(name,scope_answer):
        phase = confirmed_phase(name,scope_answer)
        query = re.sub(r'원복|복구','',name) + (' 철거' if phase=='remove' else ' 설치')
        _, index = version_paths(server,con,document_hash)
        prepared['candidates'] = candidates(index,query,document_hash=document_hash,work_target=item.get('work_target'))
    guidance=work_guidance(item,document_hash)
    prepared['coating_split_required']=compound_coating(name)
    targets=work_targets(name)
    chosen=item.get('work_target')
    if len(targets)>1:
        guidance={**(guidance or {}),'target_options':[(key,WORK_TARGETS[key][0]) for key in targets]}
    if isinstance(chosen,str) and chosen in targets and len(targets)>1:
        _, index = version_paths(server,con,document_hash)
        prepared['candidates']=candidates(index,name,document_hash=document_hash,work_target=chosen)
    scope=item.get('facility_scope')
    method=item.get('coating_method')
    if guidance and item.get('coating_kind')=='general' and isinstance(method,str):
        pages={(p,c) for p,c in guidance.get('references',()) if c==method}
        if pages:
            exact=[c for c in candidates(server.index,method,limit=None,document_hash=document_hash)
                   if (c['page'],c['code']) in pages]
            prepared['candidates']=list({(c['page'],c['code']):c for c in exact+prepared['candidates']}.values())[:8]
    if guidance and 'facility_options' in guidance and isinstance(scope,str) and scope in FACILITY_SCOPE:
        query=FACILITY_SCOPE[scope][1]
        if query:
            extra=candidates(server.index,query,document_hash=document_hash)
            combined={(c['page'],c['code']):c for c in extra+prepared['candidates']}
            prepared['candidates']=list(combined.values())[:8]
    hint=item.get('work_search_hint')
    if isinstance(hint,str) and 0<len(hint.strip())<=180:
        _, index = version_paths(server,con,document_hash)
        extra=candidates(index,hint,document_hash=document_hash)
        prepared['candidates']=list({(c['page'],c['code']):c for c in extra+prepared['candidates']}.values())[:8]
    if document_hash==PDF_HASH and item.get('insulation_target')=='parts' and (item.get('phase_group') or {}).get('phase')=='remove':
        _, index=version_paths(server,con,document_hash)
        extra=[c for code,page in [('4-1-7',979),('13-3-1',813)] for c in candidates(index,code,limit=None,document_hash=document_hash) if c['code']==code and c['page']==page]
        prepared['candidates']=list({(c['page'],c['code']):c for c in extra+prepared['candidates'] if c['code']!='4-1-4'}.values())[:8]
    registered_rules = latest_rules(con, document_hash)
    annotate(prepared['candidates'], registered_rules, document_hash)
    units={}
    for _, rule in registered_rules:
        units.setdefault((rule['page'],rule['code']),set()).add(rule['quantity']['unit'])
    if document_hash==PDF_HASH:
        for key,pilot in PILOT_STANDARDS.items():
            units.setdefault(key,set()).add('㎡' if pilot=='scaffold' else 'm')
        specs=bundled_specs(tuple((name,path,path.stat().st_mtime_ns) for name,path in spec_files().items()))
        for spec in specs.values():
            unit=definition_unit(spec)
            if unit:
                key=(spec.get('page'),spec.get('code'))
                if key not in units:
                    units[key]={unit}
    unit=prepared['unit']
    if unit:
        for candidate in prepared['candidates']:
            known=sorted(units.get((candidate['page'],candidate['code']),()))
            if not known:
                continue
            fits=any(work_conversion(unit,u) is not None for u in known)
            candidate['score']+=6 if fits else -4
            candidate['quantity_fit']=('입력 단위와 같은 물리량' if fits else f'입력 단위 {unit} · 등록 규칙 단위 {", ".join(known)}. 적용 물량을 별도 확인하세요.')
        prepared['candidates'].sort(key=lambda candidate:-candidate['score'])
    if guidance:
        prepared['work_guidance']=guidance
    prepared['work_split_required'] = scope_issue(name, scope_answer, '비계' in name or '아시바' in name) == SPLIT_MESSAGE
    phase=classify(name,scope_answer)
    is_valve=any(word in compact(name) for word in ('밸브','valve')) or bool(item.get('valve_group'))
    insulation=pipe_insulation_target(name,allow_generic=True)
    prepared['valve_removal'] = document_hash == PDF_HASH and phase=='remove' and is_valve and removal_candidate(name,scope_answer)=='4-1-7'
    is_insulation=insulation or any(word in compact(name) for word in ('보온','단열')) and any(
        word in compact(name) for word in ('밸브','valve','fitting','엘보','플랜지','행거','hanger','부속'))
    if document_hash==PDF_HASH and is_insulation and phase in ('install','remove'):
        prepared['insulation_phase']=phase
        prepared['insulation_target_required']=not item.get('insulation_target') and not item.get('phase_group') and not pipe_insulation_target(name)
    prepared['valve_intent_pending']=valve_intent_pending(item)
    if document_hash==PDF_HASH and is_insulation and prepared['work_split_required']:
        prepared['phase_group_available']=True
    valve_removal = (not item.get('valve_group') and '밸브' in compact(name) and classify(name, scope_answer) == 'remove'
                     and not any(x in compact(name) for x in ('플랜트','감압','안전밸브','알람밸브','보온')))
    prepared['rule_options'] = rule_options(con, name, prepared['candidates'], document_hash, registered_rules)
    if document_hash == PDF_HASH and is_valve:
        base = next((p for _, p in registered_rules if p['rule_key'] == '기계설비:13-1-3'), None)
        if base and base['extractor'] == EXTRACTOR_VERSION:
            prepared['valve_specs'] = [line['select'] for line in base['lines']]
    if valve_removal:
        prepared['rule_options'].sort(key=lambda r: r['removal_label'] != removal_label('5-1-1'))
    attach_question_sources(server,con,item,prepared,document_hash)
    if document_hash != PDF_HASH:
        return prepared
    prepared['scaffold_split_required'] = scaffold_scope_hold(name)
    prepared['named_scaffold_kind'] = named_scaffold_kind(name)
    prepared['scaffold_type_required'] = (prepared['family'] == 'hold' and not answers.get('pilot_standard')
                                          and ambiguous_scaffold(name))
    if prepared['candidates']:
        definitions = bundled_options(prepared['candidates'], registered_rules)
        if valve_removal:
            definitions.sort(key=lambda d: d['name']!='maint-4-1-7-removal-of-5-1-1.json')
        for c in prepared['candidates']:
            pilot = c.get('pilot')
            if pilot:
                kind=item.get('scaffold_kind')
                c['pilot_selectable'] = (pilot!='scaffold' or kind in (None,'system')) and route(
                    pilot_work_name(name,pilot,kind or 'system'),insulation_choice=pilot=='insulation',scope_answer=scope_answer) == pilot
            c['definitions'] = [d for d in definitions if (d['page'], d['code']) == (c['page'], c['code'])]
    if phase=='remove':
        removal=removal_candidate(name,scope_answer)
        targets={
            '4-1-4':('13-3-1',978,None) if insulation else None,
            '4-1-7':('13-1-3',979,'13-1-3') if prepared['valve_removal'] else None,
            '4-1-1':('1-1-2',977,None),
        }
        if entry:=targets.get(removal):
            source_code,page,base=entry
            matching=next((c for c in prepared['candidates'] if c['code']==removal and c['page']==page),None)
            if matching and (removal!='4-1-4' or matching.get('pilot_selectable')):
                prepared['removal_design']={'source_code':source_code,'code':removal,'page':page,'base_code':base}
    if prepared['family'] == 'registered':
        found = lookup(con, PDF_HASH, answers.get('rule_key'))
        pinned = answers.get('rule_id')
        if found and pinned != found[0]['rule_id']:
            old = by_id(con, pinned) if isinstance(pinned, str) else None
            prepared['rule_change'] = {
                'rule_key': found[0]['rule_key'], 'pinned_rule_id': pinned, 'latest_rule_id': found[0]['rule_id'],
                'latest_revision': found[0]['revision'],
                'differences': diff_rules(old[1], found[1]) if old and old[1]['rule_key'] == found[1]['rule_key']
                else ['이전에 선택한 개정 기록이 없습니다. 최신 개정의 내용을 확인한 뒤 선택하세요.']}
    if prepared['family'] == 'hold':
        try:
            prepared['local_review'] = assistant(server).local_review(item)
            # Unreviewed table headings do not establish field questions.
            prepared['local_review'].pop('local_questions', None)
        except (ValueError, KeyError) as ex:
            prepared['local_review'] = {'path': 'unavailable', 'ai_calls': 0, 'message': str(ex)}
    return prepared


def standard_search(server, con, query, division='', chapter='', offset=0):
    from standard_search import browse
    require(isinstance(query, str) and len(query.strip()) <= 300, '검색어는 300자까지 입력하세요.')
    require(isinstance(division, str) and isinstance(chapter, str) and
            type(offset) is int and 0 <= offset <= 10000, '품셈 탐색 조건을 확인하세요.')
    contents = browse(server.index)
    divisions = sorted({c['division'] for c in contents if c['division']})
    chapters = list(dict.fromkeys(c['chapter'] for c in contents
                                 if c['division'] == division and c['chapter']))
    rows = candidates(server.index, query, limit=None) if query.strip() else contents if division else []
    matches = [c for c in rows if (not division or c['division'] == division)
               and (not chapter or c['chapter'] == chapter)]
    registered = latest_rules(con)
    found = annotate(matches[offset:offset+15], registered)
    definitions = bundled_options(found, registered)
    specs = {}
    for name, path in spec_files().items():
        spec = json.loads(path.read_text(encoding='utf-8-sig'))
        specs.setdefault((spec.get('page'), spec.get('code')), []).append(name)
    for c in found:
        c['spec_files'] = specs.get((c['page'], c['code']), [])
        c['definitions'] = [d for d in definitions if (d['page'], d['code']) == (c['page'], c['code'])]
    return {'results': found, 'divisions': divisions, 'chapters': chapters,
            'total': len(matches), 'offset': offset, 'division': division, 'chapter': chapter}


# ---------------------------------------------------------------- uploads

def upload_bytes(value, magic, label):
    require(isinstance(value, str) and value, f'{label} 파일을 선택하세요.')
    data = base64.b64decode(value, validate=True)
    require(0 < len(data) <= MAX_FILE and data.startswith(magic), f'{label} 파일 형식 또는 크기가 올바르지 않습니다.')
    return data


def new_folder(server, prefix):
    folder = server.data / 'uploads' / f'{prefix}_{uuid.uuid4().hex}'  # a new empty directory per upload
    folder.mkdir(parents=True, exist_ok=False)
    return folder


# ---------------------------------------------------------------- wage versions

def wage_versions(con):
    reviews = {}
    for r in con.execute('SELECT * FROM wage_reviews ORDER BY review_id'):
        reviews.setdefault(r['version_id'], []).append({k: r[k] for k in ('reviewer', 'reviewed_at', 'note')})
    out = []
    for row in con.execute('SELECT * FROM wage_versions ORDER BY effective_date DESC,registered_at'):
        p = read_version(row)
        out.append({'version_id': row['version_id'], 'registered_at': row['registered_at'], 'jobs': len(p['rates']),
                    'flags': {f: sum(r['flag'] == f for r in p['rates']) for f in ('normal', 'limited_sample', 'unreported')},
                    'reviews': reviews.get(row['version_id'], []), 'documents': (p.get('source') or {}).get('documents', []),
                    'source_check': p.get('local_source_check', '원문 자동 대조 기록 없음'),
                    **{k: p.get(k) for k in ('effective_date', 'title', 'publisher', 'review_status', 'checked_as_of', 'source_url')}})
    return out


def wage_detail(con, version_id):
    row = con.execute('SELECT * FROM wage_versions WHERE version_id=?', (version_id,)).fetchone()
    require(row, '노임 버전이 없습니다.')
    return {'version_id': row['version_id'], 'dataset': read_version(row)}


def wage_stage(server, con, data):
    """Parse and check new wage material for review. Nothing is registered."""
    pdf_path = None
    if data.get('dataset_text') is not None:
        text = data['dataset_text']
        require(isinstance(text, str) and 0 < len(text) <= 2_000_000, '노임 자료 파일을 선택하세요.')
        dataset = json.loads(text.lstrip(chr(0xFEFF)))
        require(isinstance(dataset, dict), '노임 자료는 객체여야 합니다.')
    else:
        pdf = upload_bytes(data.get('pdf_b64'), b'%PDF-', '노임 PDF')
        hwpx = upload_bytes(data['hwpx_b64'], b'PK', '노임 HWPX') if data.get('hwpx_b64') else None
        effective = data.get('effective_date')
        require(effective in (None,'') or isinstance(effective,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', effective), '노임 적용일 형식을 확인하세요.')
        url = str(data.get('source_url') or '').strip()[:500] or '사용자 업로드(게시 주소 미기록)'
        folder = new_folder(server, 'wage')
        pdf_path = folder / 'wage.pdf'
        pdf_path.write_bytes(pdf)
        if hwpx is not None:
            (folder / 'wage.hwpx').write_bytes(hwpx)
        try:
            dataset = wage_collect.build_dataset(pdf_path, folder / 'wage.hwpx' if hwpx is not None else None, effective, source_url=url)
        except ValueError:
            raise
        except (RuntimeError, OSError, zipfile.BadZipFile, SyntaxError) as ex:  # unreadable PDF, archive or XML
            raise ValueError(f'업로드한 파일을 해석할 수 없습니다({type(ex).__name__}).') from None
        for doc, original in zip(dataset['source']['documents'], (data.get('pdf_name'), data.get('hwpx_name'))):
            doc['file'] = Path(str(original or doc['file'])).name[:200]
    # This is a local observation, never an assertion inherited from an uploaded JSON.
    dataset['local_source_check'] = ('구조화 자료 · 원문 자동 대조 미실시' if pdf_path is None else
                                     'PDF·HWPX 대조' if hwpx is not None else 'PDF 추출 · HWPX 대조 미실시')
    wage_collect.validate_dataset(dataset)
    comparisons, duplicate = [], None
    for row in con.execute('SELECT * FROM wage_versions ORDER BY effective_date DESC,registered_at').fetchall():
        old = read_version(row)
        comparisons.append({'old_version_id': row['version_id'], **wage_collect.compare(old, dataset)})
        if wage_collect.rate_key(old) == wage_collect.rate_key(dataset):
            duplicate = row['version_id']
    stage_id = uuid.uuid4().hex
    server.staged[stage_id] = {'dataset': dataset, 'pdf': pdf_path}
    pages = sorted({int(m.group(1)) for r in dataset['rates'] for m in [re.search(r'PDF (\d+)쪽', r['evidence'])] if m})
    return {'stage_id': stage_id, 'dataset': dataset, 'comparisons': comparisons, 'duplicate_of': duplicate,
            'from_files': pdf_path is not None, 'pages': pages if pdf_path is not None else []}


def staged(server, stage_id):
    require(stage_id in server.staged, '검토 중인 노임 자료가 없습니다. 파일을 다시 올려 검토를 준비하세요.')
    return server.staged[stage_id]


def wage_page(server, data):
    path = staged(server, data.get('stage_id'))['pdf']
    require(path is not None, '이 자료에는 원문 PDF가 없습니다.')
    with fitz.open(path) as doc:
        page = data.get('page')
        require(type(page) is int and 1 <= page <= doc.page_count, 'PDF 페이지 범위 오류')
        return doc[page - 1].get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).tobytes('png')


def wage_register(server, con, data):
    item = staged(server, data.get('stage_id'))
    version = wage_collect.register_reviewed(con, item['dataset'], data.get('reviewer'), data.get('confirmed'), data.get('note'))
    del server.staged[data['stage_id']]
    return {'version_id': version, 'versions': wage_versions(con)}


# ---------------------------------------------------------------- prices

def price_overview(con):
    sources = [dict(r) for r in con.execute(
        'SELECT source_name,source_type,source_date,kind,COUNT(*) AS count FROM price_candidates GROUP BY source_name,source_type,source_date,kind ORDER BY source_date DESC,source_name LIMIT 200')]
    selections = []
    for r in con.execute('SELECT * FROM price_selections ORDER BY selection_id DESC LIMIT 100'):
        e = json.loads(r['entry_json'])
        selections.append({'selection_id': r['selection_id'], 'reviewer': r['reviewer'], 'reason': r['reason'], 'selected_at': r['selected_at'],
                           'name': e.get('name') or '장비', 'spec': e.get('spec'), 'price': e.get('krw_per_unit') or e.get('krw_per_day'),
                           'source_date': e.get('source_date')})
    return {'sources': sources, 'selections': selections}


def price_quote(con, data):
    record = data.get('record')
    require(isinstance(record, dict), '견적 입력 형식 오류')
    record = {k: v for k, v in record.items() if v not in (None, '')}
    require(record.get('source_type') in ('supplier_quote', 'licensed_manual', 'user_input'), '직접 입력은 견적·이용 권한 자료·직접 입력만 가능합니다.')
    new, _ = prices.register(con, [record])
    clean = prices.normalize(record)
    cid = hashlib.sha256(dumps(clean).encode('utf-8')).hexdigest()
    as_of = data.get('design_date') or date.today().isoformat()
    return {'new': len(new), 'candidate': prices.describe(con, cid, clean, as_of)}


def price_import(server, con, data):
    content = upload_bytes(data.get('csv_b64'), b'', '조달청 CSV')
    dataset_date = data.get('dataset_date')
    require(isinstance(dataset_date, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', dataset_date), '데이터셋 기준일을 입력하세요.')
    require(date.fromisoformat(dataset_date) <= date.today(), '데이터셋 기준일은 미래일 수 없습니다.')
    name = Path(str(data.get('file_name') or 'pps.csv')).name
    path = new_folder(server, 'price') / (re.sub(r'[^\w.\-가-힣]', '_', name)[:150] or 'pps.csv')
    path.write_bytes(content)
    records, skipped = prices.read_pps_periodic(path, dataset_date)
    new, present = prices.register(con, records)
    return {'read': len(records), 'new': len(new), 'already_present': present, 'skipped': len(skipped), 'skipped_first': skipped[:5]}


def price_select(con, data):
    cid = data.get('candidate_id')
    require(isinstance(cid, str), '가격 후보를 선택하세요.')
    _, record = prices.get(con, cid)
    design_date, checks = data.get('design_date'), data.get('checks')
    require(isinstance(design_date, str) and isinstance(checks, dict), '설계기준일과 확인 항목이 필요합니다.')
    date.fromisoformat(design_date)
    if record['kind'] == 'material':
        line = data.get('line')
        require(isinstance(line, dict), '가격을 적용할 자재 정보가 필요합니다.')
        entry = prices.select_material(con, cid, line, design_date, data.get('reviewer'), data.get('reason'), checks)
    else:
        entry = prices.select_equipment(con, cid, data.get('spec'), design_date, data.get('reviewer'), data.get('reason'), checks)
    return {'kind': record['kind'], 'entry': entry}


# ---------------------------------------------------------------- saved runs

def runs(con):
    out = []
    for r in con.execute('SELECT run_id,created_at,wage_version_id,input_json,result_json FROM direct_cost_runs ORDER BY run_id DESC LIMIT 200'):
        inp, result = json.loads(r['input_json']), json.loads(r['result_json'])
        rules = sorted({i['answers']['rule_id'] for i in inp.get('items', []) if i.get('answers', {}).get('rule_id')})
        out.append({'run_id': r['run_id'], 'created_at': r['created_at'], 'title': inp.get('title'), 'design_date': inp.get('design_date'),
                    'total': result.get('direct_construction_total_krw'), 'full_total': result.get('final_cost', {}).get('total_krw'), 'wage_version_id': r['wage_version_id'], 'rule_ids': rules})
    return {'runs': out}


def export_saved(server, con, run_id, mode=EDITABLE):
    require(type(run_id) is int, '저장 실행 번호 오류')
    mode = output_mode(mode)
    folder = server.data / 'outputs'
    folder.mkdir(exist_ok=True)
    name = f'estimate_run_{run_id:06d}_re{datetime.now():%Y%m%d%H%M%S%f}.xlsx'
    export_run(con, run_id, folder / name, mode)  # built from the stored snapshot only
    return (folder / name).read_bytes(), name


def handle(server, con, path, data):
    """('json', value) or ('binary', bytes, mime, filename) for a screen endpoint; None if not one of these."""
    if path == '/api/rule-editor':
        return 'json', editor(assistant(server), con, data)
    if path in ('/api/evidence-unit-view', '/api/evidence-unit-review'):
        import evidence_review
        return 'json', evidence_review.handle(server, con, path, data)
    if path == '/api/ai-settings':
        with server.ai_settings_lock:
            return 'json', ai_settings(server, data) if data else ai_state(server)
    if path == '/api/ai-connect':
        return 'json', ai_connect(server, data)
    if path.startswith('/api/verify-'):
        import pdf_verify
        return 'json', pdf_verify.handle(server, con, path, data)
    if path in ('/api/equipment-profile-list','/api/equipment-profile-preview','/api/equipment-profile-approve',
                '/api/equipment-profile-source-preview','/api/equipment-profile-source-approve','/api/equipment-profile-source-attachment'):
        import equipment_profiles
        return 'json', equipment_profiles.handle(server,con,path,data)
    if path in ('/api/source-docs', '/api/source-register', '/api/source-extract', '/api/source-compare', '/api/source-ai-prepare', '/api/source-review',
                '/api/source-rule-preview','/api/source-rule-approve','/api/source-activate','/api/source-tool-preview','/api/source-tool-approve',
                '/api/source-common-preview','/api/source-common-approve'):  # TASK-011C P3
        import source_registry  # TASK-010E/F: candidate PDFs are checked and compared, never applied to calculation
        return 'json', source_registry.handle(server, con, path, data)
    if path in ('/api/plant-table-preview', '/api/plant-table-approve', '/api/plant-table-list','/api/plant-table-candidate',
                '/api/plant-continuation-review','/api/plant-continuation-history','/api/plant-edition-compare'):
        import plant_table_review
        return 'json', plant_table_review.handle(server, con, path, data)
    if path == '/api/ai-records':
        return 'json', ai_records(con, data.get('code'), assistant(server).validator_version, data.get('page'))
    png = 'image/png'
    xlsx = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    if path == '/api/rules':
        return 'json', overview(server, con)
    if path == '/api/rule-verify':
        return 'json', verify(server, con, data)
    if path == '/api/rule-approve':
        return 'json', register_rule(server, con, data)
    if path == '/api/standard-search':
        return 'json', standard_search(server, con, data.get('query'), data.get('division',''),
                                       data.get('chapter',''), data.get('offset',0))
    if path == '/api/wages':
        return 'json', {'versions': wage_versions(con)}
    if path == '/api/wage-detail':
        return 'json', wage_detail(con, data.get('version_id'))
    if path == '/api/wage-stage':
        return 'json', wage_stage(server, con, data)
    if path == '/api/wage-page':
        return 'binary', wage_page(server, data), png, None
    if path == '/api/wage-register':
        return 'json', wage_register(server, con, data)
    if path == '/api/price-overview':
        return 'json', price_overview(con)
    if path == '/api/price-search':
        kind = data.get('kind') or 'material'
        require(kind in ('material', 'equipment') and isinstance(data.get('query'), str), '검색 조건 오류')
        return 'json', prices.search(con, data['query'], kind, data.get('unit') or None, data.get('design_date') or None)
    if path == '/api/price-quote':
        return 'json', price_quote(con, data)
    if path == '/api/price-import':
        return 'json', price_import(server, con, data)
    if path == '/api/price-select':
        return 'json', price_select(con, data)
    if path == '/api/runs':
        return 'json', runs(con)
    if path == '/api/export-run':
        body, name = export_saved(server, con, data.get('run_id'), data.get('mode', EDITABLE))
        return 'binary', body, xlsx, name
    return None
