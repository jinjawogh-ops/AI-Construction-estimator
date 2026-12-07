"""AIAssistant: local search -> verified reuse or previewed AI analysis -> validation -> storage (D45-D53).

Paths
  verified_local         existing reviewed rule (calculation_records) matches: existing questions and engine, 0 AI calls
  verified_schema_local  a human-reviewed condition schema exists: local questions, calculation pending (TASK-004), 0 AI calls
  ai_cached              identical earlier request: stored unverified draft is reused, 0 AI calls, never promoted
  ai_preview             new analysis prepared; nothing is sent until enabled AND the preview hash is confirmed
Safety: one AI request at a time, no automatic retry, >=1 s between requests, local daily cap (default 100),
server quota header respected, local features keep working whatever the AI state is.
"""
from __future__ import annotations
import copy, hashlib, json, os, re, threading, time, uuid
from contextlib import closing
from dataclasses import dataclass
import sqlite3
import fitz
from db_engine import PDF_HASH, lookup
from material_engine import connect as app_connect
from ui_controller import route, prepare_item, _tokens
from pathlib import Path
from . import repository as repo
from . import completeness, recommendation
from .evidence import build_section, EXTRACTOR_VERSION
from .guard import generalize_task, check_payload, payload_hash, scan
from .prompt import (SYSTEM, OUTPUT_SCHEMA, PROMPT_VERSION, STRUCTURED_SYSTEM, STRUCTURED_OUTPUT_SCHEMA,
                     STRUCTURED_PROMPT_VERSION, REFERENCE_SYSTEM, REFERENCE_OUTPUT_SCHEMA, REFERENCE_PROMPT_VERSION,
                     SEMANTIC_SYSTEM, SEMANTIC_OUTPUT_SCHEMA, SEMANTIC_PROMPT_VERSION,
                     COMPACT_SYSTEM, COMPACT_PROMPT_VERSION, compact_schema, render)
from .provider import AIRequest, AIResult, ERROR_KINDS, strict_parse
from .questions import BUILDERS, SCHEMA_REVISION, from_ai_draft, questions as schema_questions, notices
from .rules import parse_size, range_check, cross_findings, size_rows, covers
from .validator import (validate, VALIDATOR_VERSION, STRUCTURED_VALIDATOR_VERSION, REFERENCE_VALIDATOR_VERSION,
                        SEMANTIC_VALIDATOR_VERSION, COMPACT_VALIDATOR_VERSION)

VERIFIED_SCOPE = {'2-7-2': '공통', '2-7-3': '공통', '4-1-4': '유지관리'}


@dataclass
class AIConfig:
    enabled: bool = False
    schema_mode: str = 'prompt'          # 'prompt' or 'json_schema' (server enforcement, optional)
    effort: str = 'high'
    max_tokens: int = 32768
    read_timeout: float = 900.0
    daily_limit: int = 100
    min_interval_s: float = 1.0
    max_candidates: int = 5
    public_task_only: bool = False
    total_daily_limit: int | None = None
    wire_approval: bool = False
    structured_evidence: bool = False
    reference_evidence: bool = False
    semantic_evidence: bool = False
    compact_evidence: bool = False

    @classmethod
    def from_env(cls, **kw):
        return cls(enabled=os.environ.get('ESTIMATE_AI_ENABLED') == '1', **kw)


class SendGate:
    """One outbound slot and one request interval for the whole localhost session."""
    def __init__(self):
        self.lock = threading.Lock()
        self.last_send = 0.0

    def start(self):
        delay = self.last_send + 1.0 - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self.last_send = time.monotonic()


class AIAssistant:
    def __init__(self, db_path, index_path, pdf_path, provider, config=None, doc_hash=PDF_HASH, send_gate=None):
        self.db_path, self.index_path, self.pdf_path = db_path, index_path, pdf_path
        self.provider, self.config, self.doc_hash = provider, config or AIConfig(), doc_hash
        self._jobs, self._inflight = {}, {}
        # RLock: status() is called while the job lock is held (blocked/duplicate paths in send()).
        self._send_gate = send_gate
        self._jobs_lock = threading.RLock()
        self._send_lock = send_gate.lock if send_gate is not None else threading.Lock()
        self._invalidated = False
        self._last_send = 0.0
        self.extractions = 0
        with self._doc():
            pass
        with closing(self._con()) as con:
            self.ensure_verified_schemas(con)

    # ------------------------------------------------------------ infrastructure
    @property
    def validator_version(self):
        if self.config.compact_evidence:
            return COMPACT_VALIDATOR_VERSION
        if self.config.semantic_evidence:
            return SEMANTIC_VALIDATOR_VERSION
        if self.config.reference_evidence:
            return REFERENCE_VALIDATOR_VERSION
        return STRUCTURED_VALIDATOR_VERSION if self.config.structured_evidence else VALIDATOR_VERSION

    def _con(self):
        c = app_connect(self.db_path)
        repo.init(c)
        return c

    def _doc(self):
        data = Path(self.pdf_path).read_bytes()
        if hashlib.sha256(data).hexdigest() != self.doc_hash:
            raise ValueError('등록 PDF와 다른 파일입니다.')
        return fitz.open(stream=data, filetype='pdf')

    def section(self, con, page, code):
        """Local excerpt reuse: extract once per document/standard/extractor version, then read from SQLite."""
        got = repo.load_section(con, self.doc_hash, code, page, EXTRACTOR_VERSION)
        if got:
            return got
        with self._doc() as doc, closing(sqlite3.connect(self.index_path)) as idx:
            sec, ev = build_section(doc, idx, self.doc_hash, page, code)
        self.extractions += 1
        repo.save_section(con, sec, ev)
        return repo.load_section(con, self.doc_hash, code, page, EXTRACTOR_VERSION)

    def ensure_verified_schemas(self, con):
        for code, division in VERIFIED_SCOPE.items():
            if repo.verified_schema(con, self.doc_hash, code):
                continue
            record, _ = lookup(con, self.doc_hash, division, code)
            sec, ev = self.section(con, record['start_page'], code)
            schema = BUILDERS[code](code, ev, record['record_id'])
            repo.save_schema(con, self.doc_hash, code, SCHEMA_REVISION, 'verified', schema['source'], schema)

    # ------------------------------------------------------------ local search
    def search(self, name):
        from standard_search import search
        return search(self.index_path, name, _tokens(name))

    def recommend(self, name, document_hash, hint='', target=None):
        if (not isinstance(name, str) or not 0 < len(name.strip()) <= 300
                or not isinstance(hint, str) or len(hint.strip()) > 180
                or target is not None and not isinstance(target, str)):
            raise ValueError('작업명과 검색 조건을 확인하세요.')
        if self.doc_hash != PDF_HASH or document_hash != self.doc_hash:
            raise ValueError('AI 추천은 기본 공개 원문에서 지원합니다. 이 설계의 원문은 로컬에서 검색하세요.')
        if self.provider.name != 'gemini' or not (self.config.enabled and self.config.wire_approval):
            raise ValueError('Gemini 추천을 사용하려면 AI 설정에서 외부 전송과 Gemini를 활성화하세요. 로컬 검색은 바로 사용할 수 있습니다.')
        if scan(name) or scan(hint):
            raise ValueError('전송 제한 표현이 포함되어 있습니다. 공개 가능한 일반 작업명으로 좁히거나 로컬 검색을 사용하세요.')
        selected, terms = recommendation.search_public(self.index_path, self.doc_hash, name, hint.strip(), target)
        if not selected or not terms:
            return {'path': 'no_candidate', 'ai_calls': 0,
                    'message': '추천에 보낼 공개 후보나 작업 범위를 확인하지 못했습니다. 대상·재질·공법을 구체화해 로컬에서 다시 찾으세요.'}
        messages = recommendation.messages(terms, selected)
        request = AIRequest(messages, recommendation.MAX_TOKENS, self.config.effort, recommendation.SCHEMA,
                            self.config.read_timeout)
        body = self.provider.request_body(request)
        wire, digest = self.provider.approval_wire(body)
        key = payload_hash([recommendation.VERSION, self.doc_hash, digest])
        ctx = {'prompt_version': recommendation.VERSION, 'recommendation_candidates': selected}
        preview = {'payload_sha256': digest, 'chars': sum(len(m['content']) for m in messages),
                   'body': body, 'wire_body': wire.decode('utf-8'), 'wire_url': self.provider.url,
                   'guard_problems': check_payload(messages), 'transmission_enabled': self.config.enabled,
                   'schema_mode': 'json_schema', 'max_tokens': request.max_tokens,
                   'effort': body['body']['generationConfig'].get('thinkingConfig', {}).get('thinkingLevel')}
        return self.preview_job({'ctx': ctx, 'key': key, 'base': {'candidates': selected},
                                 'preview': preview, 'body': body, 'request': request})

    # ------------------------------------------------------------ analysis entry point
    def analyze(self, item):
        name = (item or {}).get('work_name') or ''
        if not isinstance(name, str) or not name.strip():
            raise ValueError('작업명을 입력하세요.')
        with closing(self._con()) as con:
            family = route(name)
            if family in ('scaffold', 'insulation'):
                p = prepare_item(con, self.index_path, item)
                code = p['result']['code']
                schema = repo.verified_schema(con, self.doc_hash, code) if code else None
                return {'path': 'verified_local', 'ai_calls': 0, 'family': family, 'code': code,
                        'prepared': p, 'verified_schema_source': schema['source'] if schema else None,
                        'held': bool(p['result']['blockers']),
                        'ai_optional': bool(p['result']['blockers']), 'calculation': p['result']['status']}
            cands = self.search(name)
            if not cands:
                return {'path': 'no_candidate', 'ai_calls': 0, 'message': '원문 후보가 없습니다. 작업명을 확인하세요.'}
            primary, chosen = self._choose(cands)
            if len({c['code'] for c in chosen}) != len(chosen):
                return {'path':'no_candidate','ai_calls':0,'candidates':chosen,
                        'message':'동일 번호의 부문·쪽을 먼저 확인하세요. 적용 판단불가.'}
            registered = self._registered(con, primary)
            if registered:  # D47: a person-reviewed calculation rule is reused without any AI call
                return {'path': 'registered_rule_local', 'ai_calls': 0, 'code': primary[0]['code'], 'rule_keys': registered,
                        'message': '검토·등록된 계산 규칙이 있습니다. 규칙(rule_key)을 선택해 조건을 입력하세요.'}
            schema = repo.verified_schema(con, self.doc_hash, f"{primary[0]['page']}:{primary[0]['code']}")
            if schema:
                ans = item.get('answers') or {}
                sec, ev = self.section(con, primary[0]['page'], primary[0]['code'])
                rng = range_check(sec['code'], ev, sec['tables'], parse_size(name))
                held = [f"{sec['code']} 표의 최대 규격 {rng['max_listed_mm']}mm < 요청 {rng['size_mm']}mm: 보간·외삽 금지"] \
                    if rng['status'] == 'out_of_range' else []
                return {'path': 'verified_schema_local', 'ai_calls': 0, 'code': primary[0]['code'],
                        'schema_source': schema['source'], 'questions': schema_questions(schema['payload'], ans),
                        'notices': notices(schema['payload']), 'calculation': 'pending_task004',
                        'application_held': bool(held), 'local_holds': held}
            if self.config.wire_approval:
                with self._doc():
                    pass
            prep = self._prepare(con, name, item, chosen, primary)
            ctx, key, base = prep['ctx'], prep['key'], prep['base']
            cached = repo.cache_get(con, key)
            if cached and self._reusable(con, cached['draft_id'], ctx):
                v = repo.latest_validation(con, cached['draft_id'])
                return {'path': 'ai_cached', 'ai_calls': 0, 'draft_id': cached['draft_id'],
                        'status': repo.draft_state(con, cached['draft_id']), 'findings': v['findings'], **base}
        return self.preview_job(prep)

    def _choose(self, cands):
        """Primary candidates and the ones examined with them: primary, standards referring to a primary, then others."""
        top = cands[0]['score']
        primary = [c for c in cands if c['score'] == top][:2]
        primary_keys = {(c['page'], c['code']) for c in primary}
        comparisons = [c for c in cands if (c['page'], c['code']) not in primary_keys and c['score'] >= 5]
        references = [c for c in comparisons if any((p['page'], p['code']) in c['reference_targets'] for p in primary)]
        return primary, (primary + references[:2] + [c for c in comparisons if c not in references[:2]])[:self.config.max_candidates]

    def local_review(self, item):
        """TASK-006A: holds, rule conflicts and open questions found from the registered text alone.
        No job, no cache lookup, no preview and no provider call."""
        name = (item or {}).get('work_name') or ''
        if not isinstance(name, str) or not name.strip():
            raise ValueError('작업명을 입력하세요.')
        cands = self.search(name)
        if not cands:
            return {'path': 'no_candidate', 'ai_calls': 0, 'message': '원문 후보가 없습니다. 작업명을 확인하세요.'}
        primary, chosen = self._choose(cands)
        if len({c['code'] for c in chosen}) != len(chosen):
            return {'path': 'no_candidate', 'ai_calls': 0, 'message': '동일 번호의 부문·쪽을 먼저 확인하세요. 적용 판단불가.'}
        with closing(self._con()) as con:
            base = self._prepare(con, name, item, chosen, primary)['base']
        return {'path': 'local_only', 'ai_calls': 0, **base}

    def _registered(self, con, primary):
        """Rule keys registered for the primary standard itself (same page) and removal rules built on it."""
        from standard_rules import list_rules, lookup as rule_lookup
        keys = []
        for key in sorted({r['rule_key'] for r in list_rules(con, self.doc_hash)}):
            p = rule_lookup(con, self.doc_hash, key)[1]
            base = (p['base_rule'] or {}).get('rule_key')
            target = rule_lookup(con, self.doc_hash, base)[1] if base else p
            if any((target['page'], target['code']) == (c['page'], c['code']) for c in primary):
                keys.append(key)
        return keys

    def _reusable(self, con, draft_id, ctx):
        """A cached draft is used only if the current validator version passed it and it still passes now."""
        v, d = repo.latest_validation(con, draft_id), repo.draft(con, draft_id)
        if not (v and d and v['validator_version'] == self.validator_version and v['status'] == 'review_required'):
            return False
        data = d['payload']
        parsed = strict_parse(data['raw_content'])[0] if (self.config.reference_evidence or self.config.semantic_evidence
                                                         or self.config.compact_evidence) else data['parsed']
        return parsed is not None and validate(parsed, ctx)['status'] == 'review_required'

    def preview_job(self, prep):
        ctx, key, base = prep['ctx'], prep['key'], prep['base']
        job_id = uuid.uuid4().hex
        with self._jobs_lock:
            if self._invalidated:
                raise ValueError('AI 설정이 변경됐습니다. 요청을 다시 준비하세요.')
            for existing in self._jobs.values():
                if existing['cache_key'] != key:
                    continue
                if 'recommendation_candidates' in ctx and existing.get('status') == 'recommendation_ready':
                    return {'path': 'recommendation_cached', 'ai_calls': 0, **self.status(existing['job_id']), **base}
                if existing['state'] in ('awaiting_confirmation', 'sending', 'validating'):
                    return {'path':'ai_preview', 'ai_calls':0, 'job_id':existing['job_id'],
                            'preview':copy.deepcopy(existing['preview']), **base}
            self._jobs[job_id] = {'job_id': job_id, 'state': 'awaiting_confirmation', 'created': time.time(),
                                  'started': None, 'finished': None, 'cache_key': key, 'preview': prep['preview'],
                                  'ctx': ctx, 'body': prep['body'], 'request': prep['request'], 'result': None}
        return {'path': 'ai_preview', 'ai_calls': 0, 'job_id': job_id, 'preview': copy.deepcopy(prep['preview']), **base}

    def _prepare(self, con, name, item, chosen, primary, focus_size=False):
        """Evidence, local findings, generalized task, payload, hashes and validation context."""
        if len({c['code'] for c in chosen}) != len(chosen):
            raise ValueError('동일 번호 복수 원문은 분리하여 검토하세요.')
        sections = [self.section(con, c['page'], c['code']) for c in chosen]
        size = parse_size(name)
        info = {sec['code']: {'title': sec['title'], 'notes': [(e['evidence_id'], e['text']) for e in ev if e['kind'] == 'note'],
                              'range': range_check(sec['code'], ev, sec['tables'], size,
                                                   include_columns=self.config.reference_evidence or self.config.semantic_evidence
                                                   or self.config.compact_evidence)}
                for sec, ev in sections}
        local = cross_findings(info, [c['code'] for c in primary])
        gen = generalize_task(name, [s['title'] for s, _ in sections], item.get('quantity'), item.get('unit'))
        if self.config.public_task_only:
            # UI work names and free-form quantities stay local. Cite only indexed public titles.
            gen = {'text': '적용 검토 ' + ' / '.join(c['title'] for c in primary), 'dropped_count': len(name.split())}
        excerpt = sections
        if focus_size and size is not None:
            excerpt = []
            for sec, ev in sections:
                selected = {}
                for table, rows in size_rows(ev, sec['tables']).items():
                    labels = {label for label, bounds in rows if covers(bounds, size)}
                    if not labels:
                        labels = {max(rows, key=lambda pair: pair[1][1])[0]}
                    selected[table] = labels
                excerpt.append((sec,[e for e in ev if e['kind'] != 'cell' or e['table_no'] not in selected
                                     or (e['row_path'] and e['row_path'][-1] in selected[e['table_no']])]))
        user, omitted, sent_ids = render(gen['text'], excerpt, [c['code'] for c in primary],
                                         literal_ids=self.config.reference_evidence or self.config.semantic_evidence
                                         or self.config.compact_evidence)
        if focus_size:
            user += '\n표는 요청 규격 또는 경계 행만 발췌했다. 범위 밖이면 적용을 보류하라.'
        if not self.config.public_task_only:
            user += self._range_statement(sections, size, local, [c['code'] for c in primary], sent_ids)
        system, output_schema, prompt_version = SYSTEM, OUTPUT_SCHEMA, PROMPT_VERSION
        if self.config.compact_evidence:
            note_ids = {e['evidence_id'] for _, ev in sections for e in ev if e['kind'] == 'note'} & sent_ids
            system, prompt_version = COMPACT_SYSTEM, COMPACT_PROMPT_VERSION
            output_schema = compact_schema([s['code'] for s, _ in sections], note_ids)
        elif self.config.semantic_evidence:
            system, output_schema, prompt_version = SEMANTIC_SYSTEM, SEMANTIC_OUTPUT_SCHEMA, SEMANTIC_PROMPT_VERSION
        elif self.config.reference_evidence:
            system, output_schema, prompt_version = REFERENCE_SYSTEM, REFERENCE_OUTPUT_SCHEMA, REFERENCE_PROMPT_VERSION
        elif self.config.structured_evidence:
            system, output_schema, prompt_version = STRUCTURED_SYSTEM, STRUCTURED_OUTPUT_SCHEMA, STRUCTURED_PROMPT_VERSION
        messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]
        schema = output_schema if self.config.schema_mode == 'json_schema' else None
        request = AIRequest(messages, self.config.max_tokens, self.config.effort, schema, self.config.read_timeout)
        body = self.provider.request_body(request)  # TASK-009: each provider serializes (and is approved) in its own form
        if self.provider.name == 'gemini':
            effort = body['body']['generationConfig'].get('thinkingConfig', {}).get('thinkingLevel')
        else:
            effort = body.get('reasoning_effort')
        wire, digest = self.provider.approval_wire(body) if self.config.wire_approval else (None, payload_hash(body))
        key = hashlib.sha256(json.dumps({
            'provider': self.provider.name, 'model': self.provider.model, 'effort': effort,
            'body_sha256': digest, 'conditions': item.get('answers', {}), 'validator': self.validator_version,
            'prompt': prompt_version, 'schema_mode': self.config.schema_mode, 'doc': self.doc_hash, 'extractor': EXTRACTOR_VERSION,
            'excerpts': [s['excerpt_sha256'] for s, _ in sections], 'task': gen['text'],
            'codes': [s['code'] for s, _ in sections]}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        problems = check_payload(messages) + [f'task_blocked:{k}' for k in scan(gen['text'])]
        if self.config.public_task_only and any(f['code'] == 'size_out_of_range' for f in local):
            problems.append('local_size_out_of_range')
        ctx = {'document_hash': self.doc_hash, 'codes': [s['code'] for s, _ in sections],
               'primary': [c['code'] for c in primary], 'local_task': name,
               'evidence': {e['evidence_id']: e for _, ev in sections for e in ev}, 'section_pages': {s['code']:s['start_page'] for s, _ in sections}, 'sent_ids': sorted(sent_ids),
               'task_text': gen['text'], 'size_mm': size, 'local_findings': local, 'prompt_version': prompt_version,
               'compact_projection': self.config.compact_evidence,
               'excerpts': {s['code']: s['excerpt_sha256'] for s, _ in sections},  # TASK-008C: evidence the draft was made from
               'tables': {s['code']: s['tables'] for s, _ in sections}}
        base = {'candidates': [{'code': c['code'], 'title': c['title'], 'pdf_page': c['page'],
                                'retrieval_status': c.get('status', '관련 검토 후보'), 'role': 'primary' if c in primary else 'reference' if any((p['page'], p['code']) in c.get('reference_targets', ()) for p in primary) else 'comparison'}
                               for c in chosen],
                'local_findings': local, 'ranges': {k: v['range'] for k, v in info.items()},
                **completeness.user_view(completeness.requirements(ctx))}
        # Different mandatory items must not share a job or a cached draft, even with the same outbound text.
        need = completeness.requirements(ctx)
        key = hashlib.sha256((key + json.dumps([[h['kind'] for h in need['holds']], [q['key'] for q in need['questions']],
                                                [r['evidence_id'] for r in need['rules']]], ensure_ascii=False)).encode()).hexdigest()
        preview = {'payload_sha256': digest, 'chars': sum(len(m['content']) for m in messages),
                   'body': copy.deepcopy(body), 'messages': messages, 'omitted': omitted, 'guard_problems': problems, 'task_generalized': gen['text'],
                   'task_terms_dropped': gen['dropped_count'], 'transmission_enabled': self.config.enabled,
                   'schema_mode': self.config.schema_mode, 'effort': effort}
        if wire is not None:
            preview.update(wire_url=self.provider.url, wire_body=wire.decode('utf-8'))
        return {'ctx': ctx, 'key': key, 'base': base, 'preview': preview, 'body': body, 'request': request}

    @staticmethod
    def _range_statement(sections, size, local, primary, sent_ids):
        """Local size judgement with its source cell, stated in the excerpt instead of left for the model to infer."""
        out = []
        for sec, ev in sections:
            tables = size_rows(ev, sec['tables'])
            if size is not None:  # a size listed in any table of the standard is not out of range for it
                listed = {t: rows for t, rows in tables.items() if any(covers(bounds, size) for _, bounds in rows)}
                tables = listed or tables
            for table, rows in tables.items():
                if size is None:
                    if sec['code'] in primary:
                        out.append(f"- {sec['code']} 표 t{table}: 작업 규격 미확인. 규격을 질문한다.")
                    continue
                hit = [label for label, bounds in rows if covers(bounds, size)]
                label = hit[0] if hit else max(rows, key=lambda r: r[1][1])[0]
                cite = next((e['evidence_id'] for e in ev if e['kind'] == 'cell' and e['table_no'] == table
                             and e['row_path'] and e['row_path'][-1] == label and e['evidence_id'] in sent_ids), None)
                cite = f' (근거 {cite})' if cite else ''
                if hit:
                    out.append(f"- {sec['code']} 표 t{table}: 요청 {size}mm는 '{label}' 행에 해당{cite}")
                elif size > max(bounds[1] for _, bounds in rows):
                    out.append(f"- {sec['code']} 표 t{table}: 범위 초과. 요청 {size}mm > 최대 행 '{label}'{cite}. 적용 보류, 보간·외삽·다른 행 대체 금지")
                else:
                    out.append(f"- {sec['code']} 표 t{table}: 요청 {size}mm에 해당하는 행 없음. 적용 보류, 보간·대체 금지")
        out += [f"- {f['message']} (근거 {', '.join(f['evidence_ids'])})" for f in local if f['code'] == 'removal_ratio_base_missing']
        return ('\n[로컬 규격 판정] (원문 표를 Python이 확인한 결과)\n' + '\n'.join(out)) if out else ''

    def context_for(self, work_name, entries, primary_codes, item=None, focus_size=False):
        """Validation context for an explicit candidate set [(page, code)] (tests and review tools)."""
        with closing(self._con()) as con, closing(sqlite3.connect(self.index_path)) as idx:
            chosen = []
            for page, code in entries:
                title = idx.execute('SELECT title FROM headings WHERE page=? AND code=?', (page, code)).fetchone()[0]
                chosen.append({'page': page, 'code': code, 'title': title, 'score': 0})
            primary = [c for c in chosen if c['code'] in primary_codes]
            return self._prepare(con, work_name, item or {'work_name': work_name}, chosen, primary, focus_size)

    # ------------------------------------------------------------ sending
    def _blocked(self, job, reason):
        job.update(state='blocked', blocked_reason=reason)
        return self.status(job['job_id'])

    def invalidate(self):
        with self._jobs_lock:
            self._invalidated = True

    def _run_fields(self, job):
        return {'provider': self.provider.name, 'model': self.provider.model, 'effort': job['preview']['effort'],
                'prompt_version': job['ctx']['prompt_version'], 'schema_mode': job['preview']['schema_mode'], 'cache_key': job['cache_key'],
                'document_hash': self.doc_hash, 'payload_sha256': job['preview']['payload_sha256'],
                'payload_chars': job['preview']['chars']}

    def send(self, job_id, confirm_sha256, wait=True):
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None or self._invalidated:
                raise ValueError('분석 작업이 없거나 AI 설정이 변경됐습니다.')
            if job['state'] in ('sending', 'validating', 'done', 'failed'):
                return self.status(job_id)
            if not self.config.enabled:
                return self._blocked(job, 'transmission_disabled')
            if confirm_sha256 != job['preview']['payload_sha256']:
                return self._blocked(job, 'confirmation_mismatch')
            if job['preview']['guard_problems']:
                return self._blocked(job, 'guard_blocked')
            other = self._inflight.get(job['cache_key'])
            if other and other != job_id:
                return self.status(other)
            if not self._send_lock.acquire(blocking=False):
                return self._blocked(job, 'busy_local')
            reserved = False
            try:
                if self._send_gate is None and time.monotonic() - self._last_send < self.config.min_interval_s:
                    return self._blocked(job, 'too_soon')
                if self.config.wire_approval:
                    if not self.provider.key():
                        job.update(state='failed', status='analysis_failed', error_kind='auth', message=ERROR_KINDS['auth'])
                        return self.status(job_id)
                    with self._doc():
                        pass
                with closing(self._con()) as con:
                    run_id, reason = repo.reserve_run(con, self._run_fields(job), self.config.daily_limit,
                                                      self.config.total_daily_limit)
                if reason:
                    return self._blocked(job, reason)
                self._inflight[job['cache_key']] = job_id
                job.update(state='sending', started=time.time(), blocked_reason=None, run_id=run_id)
                reserved = True
            finally:
                if not reserved:
                    self._send_lock.release()
        if wait:
            self._run(job)
        else:
            threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return self.status(job_id)

    def _run(self, job):
        try:
            req = job['request']
            body = self.provider.request_body(req)
            digest = self.provider.approval_wire(body)[1] if self.config.wire_approval else payload_hash(body)
            if digest != job['preview']['payload_sha256']:
                raise ValueError('승인 본문 변경')  # e.g. provider or model changed after the preview
            if self.config.wire_approval:
                self.provider.approve_wire(digest)
            if self._send_gate is not None:
                self._send_gate.start()
            with self._jobs_lock:
                cancelled = self._invalidated
            if cancelled:
                with closing(self._con()) as con:
                    repo.finish_run(con, job['run_id'], AIResult(ok=False), 'settings_changed')
                job.update(state='failed', status='analysis_failed', error_kind='settings_changed',
                           message='전송 전에 AI 설정이 변경됐습니다. 요청을 다시 준비하세요.')
                return
            self._last_send = time.monotonic()
            res = self.provider.send(req)
            job['state'] = 'validating'
            self._process(job, res)
        except Exception as ex:  # the committed reservation survives if processing is interrupted
            job.update(state='failed', status='analysis_failed', error_kind='internal_error', message=type(ex).__name__)
            with closing(self._con()) as con:
                repo.finish_run(con, job['run_id'], AIResult(ok=False), 'internal_error')
        finally:
            job['finished'] = time.time()
            with self._jobs_lock:
                self._inflight.pop(job['cache_key'], None)
            self._send_lock.release()

    def _process(self, job, res):
        job['usage'] = res.usage or {}
        run_id = job['run_id']
        with closing(self._con()) as con:
            if not res.ok:
                repo.finish_run(con, run_id, res, res.error_kind, [res.error_kind])
                return job.update(state='failed', status='analysis_failed', error_kind=res.error_kind,
                                  message=ERROR_KINDS.get(res.error_kind, res.error_kind), manual_retry_allowed=True)
            parsed, problems = strict_parse(res.content, res.finish_reason)
            if parsed is None:
                repo.finish_run(con, run_id, res, 'invalid_json', problems)
                return job.update(state='failed', status='analysis_failed', error_kind='invalid_json',
                                  message=ERROR_KINDS['invalid_json'], problems=problems, manual_retry_allowed=True)
            if 'recommendation_candidates' in job['ctx']:
                try:
                    result = recommendation.checked_result(parsed, job['ctx']['recommendation_candidates'],
                                                               recommendation.public_catalog(self.index_path, self.doc_hash),
                                                               self.doc_hash)
                except ValueError as error:
                    repo.finish_run(con, run_id, res, str(error), [str(error)])
                    return job.update(state='failed', status='recommendation_rejected', error_kind=str(error),
                                      message='추천 형식 또는 원문 식별자가 일치하지 않습니다. 로컬 후보를 확인하세요.')
                repo.finish_run(con, run_id, res)
                return job.update(state='done', status='recommendation_ready', recommendation=result)
            v = validate(parsed, job['ctx'])
            if v['status'] == 'analysis_failed':
                repo.finish_run(con, run_id, res, 'invalid_json', v['format_problems'])
                return job.update(state='failed', status='analysis_failed', error_kind='invalid_json',
                                  message='출력 형식(스키마·타입) 오류', problems=v['format_problems'], manual_retry_allowed=True)
            repo.finish_run(con, run_id, res)
            draft_id = repo.save_draft(con, self.doc_hash, {
                'prompt_version': job['ctx']['prompt_version'], 'provider': self.provider.name, 'model': self.provider.model,
                'cache_key': job['cache_key'], 'run_id': run_id, 'codes': job['ctx']['codes'], 'raw_content': res.content,
                'section_pages': job['ctx']['section_pages'], 'sent_ids': job['ctx']['sent_ids'], 'task_text': job['ctx']['task_text'],
                'parsed': v.get('parsed', parsed),
                'extractor': EXTRACTOR_VERSION, 'excerpts': job['ctx']['excerpts']})
            repo.attach_draft(con, run_id, draft_id)
            repo.save_validation(con, draft_id, self.validator_version, v['status'], v['findings'], job['ctx']['local_findings'])
            if v['status'] == 'review_required':
                # Only validated drafts are reused; an evidence-failed draft stays as an audit record so the
                # user can deliberately request a new analysis of the same input.
                repo.cache_put(con, job['cache_key'], run_id, draft_id)
            job.update(state='done', status=v['status'], draft_id=draft_id, findings=v['findings'])

    def status(self, job_id):
        with self._jobs_lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise ValueError('분석 작업이 없습니다.')
        end = job['finished'] or time.time()
        is_recommendation = 'recommendation_candidates' in job['ctx']
        details = ({'recommendation': job.get('recommendation')} if is_recommendation
                   else completeness.user_view(completeness.requirements(job['ctx'])))
        return {'job_id': job_id, 'state': job['state'], 'status': job.get('status'),
                'state_label': repo.STATES.get(job.get('status'), job['state']),
                'elapsed_s': round(end - job['started'], 1) if job['started'] else 0.0,
                'error_kind': job.get('error_kind'), 'message': job.get('message'), 'problems': job.get('problems'),
                'usage': job.get('usage', {}),
                'blocked_reason': job.get('blocked_reason'), 'draft_id': job.get('draft_id'),
                'findings': job.get('findings'), 'manual_retry_allowed': job.get('manual_retry_allowed', False),
                **details,
                'auto_retry': False}

    # ------------------------------------------------------------ human review
    def review(self, draft_id, reviewer, decision, checked_evidence_ids, note=''):
        """Record a person's decision. Approval needs a passing validation and every cited evidence ID
        re-checked against the registered document. Results never enter calculation_records."""
        if decision not in ('approved', 'rejected', 'needs_changes'):
            raise ValueError('검토 결정 값 오류')
        if not isinstance(reviewer, str) or not reviewer.strip():
            raise ValueError('검토자 이름이 필요합니다.')
        with closing(self._con()) as con:
            d = repo.draft(con, draft_id)
            if d is None:
                raise ValueError('초안이 없습니다.')
            if d['document_hash'] != self.doc_hash:
                raise ValueError('다른 PDF 버전의 초안은 검토할 수 없습니다.')
            v = repo.latest_validation(con, draft_id)
            if v is None:
                raise ValueError('검증되지 않은 초안은 검토할 수 없습니다.')
            parsed = d['payload']['parsed']
            cited = sorted({e for k in ('candidate_judgments', 'conditions', 'questions', 'rules') for x in parsed.get(k, [])
                            for e in x.get('evidence_ids', []) + [y['evidence_id'] for y in x.get('values', [])]})
            if decision == 'approved':
                if v['validator_version'] != self.validator_version:
                    raise ValueError('이전 검증기 버전으로 검증된 초안은 승인할 수 없습니다. 다시 분석해 검증하세요.')
                if v['status'] != 'review_required':
                    raise ValueError('근거·완전성 검증에 실패한 초안은 승인할 수 없습니다.')
                missing = sorted(set(cited) - set(checked_evidence_ids or []))
                if missing:
                    raise ValueError('검토자가 확인하지 않은 근거가 있습니다: ' + ', '.join(missing[:5]))
                current = repo.evidence_lookup(con, self.doc_hash, cited, d['payload'].get('section_pages', {}), EXTRACTOR_VERSION)
                if set(current) != set(cited):
                    raise ValueError('현재 원문 근거와 일치하지 않는 ID가 있습니다.')
                now = {code: self.section(con, page, code)[0]['excerpt_sha256'] for code, page in d['payload'].get('section_pages', {}).items()}
                if d['payload'].get('excerpts') != now:  # TASK-008C: same IDs can carry different labels after an extractor change
                    raise ValueError('AI 초안을 만든 뒤 근거 추출기 또는 원문 발췌가 바뀌었습니다. 같은 작업을 다시 분석·검증한 뒤 승인하세요.')
            review_id = repo.save_review(con, draft_id, v['validation_id'], reviewer.strip(), decision,
                                         sorted(checked_evidence_ids or []), note)
            out = {'review_id': review_id, 'decision': decision, 'state': repo.draft_state(con, draft_id)}
            if decision == 'approved':
                codes = [j['code'] for j in parsed['candidate_judgments'] if j['fit'] in ('적합', '조건부')]
                rid = repo.save_reviewed_rule(con, review_id, draft_id, self.doc_hash, codes,
                                              {'parsed': parsed, 'validation_id': v['validation_id']})
                for code in codes:
                    schema = from_ai_draft(code, parsed)
                    if schema['conditions']:
                        repo.save_schema(con, self.doc_hash, f"{d['payload']['section_pages'][code]}:{code}", f'review-{review_id}', 'verified', f'rule_reviews:{review_id}', schema)
                out.update(reviewed_rule_id=rid, state=repo.draft_state(con, draft_id), calculation_enabled=False,
                           note='계산에는 standard_rules.py의 verify·approve(사람 승인)로 등록한 규칙만 사용합니다.')
            return out
