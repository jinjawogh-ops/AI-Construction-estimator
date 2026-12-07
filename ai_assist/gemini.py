"""Google Gemini provider (TASK-009). Moved from diagnostics/gemini_probe.py, where it passed the TASK-008B live calls.

generateContent with responseJsonSchema; key only in the x-goog-api-key header to the official host, never stored or
logged; redirects refused; no automatic retry; HTTP and transport failures are returned as error kinds.
The approval hash covers the provider URL (which names the model) and the exact request body.
"""
from __future__ import annotations
import base64, getpass, hashlib, json, socket, sys, time, urllib.error, urllib.request
from datetime import datetime

import fitz

from .provider import AIResult, Provider
from .guard import request_hash

HOST = 'https://generativelanguage.googleapis.com/v1beta/models/'
MAX_CALLS = 100  # per provider object; the runner's daily cap (D53) applies on top
# Official model pages (aistudio.google.com/docs/models/*, read 2026-11-30): all stable, text/image/PDF input,
# structured output, 1,048,576 input / 65,536 output tokens.
MODELS = {'gemini-3.5-flash-lite': ('minimal', 'low', 'medium', 'high'),   # primary candidate, default thinking minimal
          'gemini-3.1-flash-lite': ('minimal', 'low', 'medium', 'high'),   # fallback, default minimal
          'gemini-3.8-flash': ('low', 'medium', 'high')}                   # fallback, default medium; minimal is an error
_S = {'type': 'string'}
READ_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['tables', 'notes', 'uncertain'],
    'properties': {
        'tables': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['title', 'unit_basis', 'cells'],
            'properties': {'title': _S, 'unit_basis': _S, 'cells': {'type': 'array', 'items': {
                'type': 'object', 'additionalProperties': False, 'required': ['row', 'col', 'value', 'unit'],
                'properties': {'row': {'type': 'array', 'items': _S}, 'col': {'type': 'array', 'items': _S},
                               'value': _S, 'unit': _S}}}}}},
        'notes': {'type': 'array', 'items': _S},
        'uncertain': {'type': 'array', 'items': _S}}}
READ_PROMPT = '''첨부 자료는 공개된 2026 건설공사 표준품셈 PDF의 한 쪽이다. 이 쪽의 모든 표와 주석을 원문 그대로 판독하라.
- 표마다 숫자가 있는 모든 칸을 cells에 하나씩 적는다. row는 그 칸의 행 라벨을 바깥쪽에서 안쪽 순서로, col은 열 머리글을 위에서 아래 순서로 원문 표기대로 적는다.
- 여러 행에 걸친 병합 칸의 값은 한 번만 적고, row에는 그 병합 칸이 속한 공통 라벨만 적는다.
- 앞 표와 같은 행 순서로 이어지는 표에 행 라벨이 없으면, 순서로 대응되는 앞 표의 행 라벨을 쓴다. 대응을 확신할 수 없으면 row를 빈 목록으로 두고 uncertain에 적는다.
- value는 원문 숫자 표기 그대로 적는다(소수점·자릿수 유지). unit은 열 머리글, 행, 표 위 표기에서 읽은 단위이며 없으면 빈 문자열이다.
- 표 위의 기준 표기(예: (m당), (단위:%))는 unit_basis에, 표 제목은 title에 적는다. 없으면 빈 문자열이다.
- notes에는 [주], 비고, 표 밖 본문 문장을 원문 그대로 순서대로 한 항목씩 적는다. 쪽 번호와 머리글·바닥글은 제외한다.
- 읽을 수 없거나 불확실한 칸은 추정하지 말고 uncertain에 위치와 이유를 적는다. 계산하거나 빠진 값을 보완하지 않는다.'''


def gemini_schema(schema):
    """Gemini documents enum for strings and numbers only; boolean enums are dropped here.
    The client-side validator still rejects auto_apply != false."""
    if isinstance(schema, dict):
        out = {k: gemini_schema(v) for k, v in schema.items()}
        if out.get('type') == 'boolean':
            out.pop('enum', None)
        return out
    if isinstance(schema, list):
        return [gemini_schema(x) for x in schema]
    return schema


# ---------------------------------------------------------------- transport and provider

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect is returned as an HTTP error, never followed with the key


def urllib_transport(method, url, key, body, timeout):
    if not url.startswith(HOST):
        raise ValueError('공식 Gemini 주소만 허용합니다.')
    req = urllib.request.Request(url, data=body, method=method, headers={'Content-Type': 'application/json'})
    req.add_unredirected_header('x-goog-api-key', key)
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def hidden_key():
    if not (sys.stdin and sys.stdin.isatty()):
        return ''
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        return getpass.getpass('Gemini API 키(입력이 화면에 표시되지 않으며 저장하지 않음): ').strip()


def classify(status, err):
    msg = json.dumps(err, ensure_ascii=False).lower()
    if status == 401 or 'api_key_invalid' in msg or 'api key not valid' in msg or 'api key expired' in msg:
        return 'auth'
    if status == 403:
        return 'auth'  # permission_denied: key restriction, leaked key, project verification or billing
    if status == 402:
        return 'quota_exhausted'  # payment_required: prepaid credit depleted (this tool never enables billing)
    if status == 429:
        return 'quota_exhausted' if ('quota_exceeded' in msg or 'per day' in msg or 'daily' in msg) else 'rate_limited'
    if status == 400 and 'token' in msg and ('exceed' in msg or 'too long' in msg or 'limit' in msg):
        return 'context_overflow'
    if status == 503:
        return 'server_busy'
    if status >= 500:
        return 'server_error'
    return 'bad_request'


USAGE = {'promptTokenCount': 'prompt_tokens', 'candidatesTokenCount': 'completion_tokens',
         'thoughtsTokenCount': 'reasoning_tokens', 'totalTokenCount': 'total_tokens'}


class GeminiProvider(Provider):
    """Provider interface (ai_assist.provider) for Gemini generateContent. Never raises for HTTP/transport errors."""
    name = 'gemini'

    def __init__(self, model, key_source=hidden_key, transport=urllib_transport, timeout=180.0, max_calls=8, thinking=None):
        if model not in MODELS:
            raise ValueError(f'확인한 모델 ID만 허용합니다: {", ".join(MODELS)}')
        if thinking is not None and thinking not in MODELS[model]:
            raise ValueError(f'{model}의 thinking 단계: {", ".join(MODELS[model])}')
        if not 1 <= max_calls <= MAX_CALLS:
            raise ValueError(f'호출 상한은 1~{MAX_CALLS}회입니다.')
        self.model, self.thinking, self.timeout, self.max_calls = model, thinking, float(timeout), max_calls
        self._key_source, self._transport, self._key = key_source, transport, None
        self.calls, self.log, self.last_raw, self.step = 0, [], None, 'text'
        self.approved = None  # {step: request SHA-256} shown to the user before SEND; anything else is refused

    def __repr__(self):
        return f'GeminiProvider(model={self.model!r})'

    @property
    def url(self):
        return HOST + self.model + ':generateContent'

    def request_body(self, request):
        """What the person approves: endpoint (with the model) and the exact generateContent body."""
        return {'url': self.url, 'body': self.text_payload(request.messages, request.response_schema, request.max_tokens)}

    def key(self):
        if self._key is None:
            self._key = self._key_source() or ''
        return self._key

    @staticmethod
    def wire(method, path, payload):
        """Exact bytes sent and the SHA-256 of method, URL and body. The key travels only in a header."""
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        return body, request_hash(method, HOST + path, body)

    def approval_wire(self, request):
        return self.wire('POST', self.model + ':generateContent', request['body'])

    def approve_wire(self, digest):
        self.approved = {'text': digest}

    def _call(self, method, path, payload, timeout=None):
        """-> (status, decoded JSON or None, text, elapsed) or an AIResult describing why nothing usable came back."""
        if self.calls >= self.max_calls:
            return AIResult(ok=False, error_kind='call_limit', error_message=f'호출 상한 {self.max_calls}회 도달 — 전송하지 않음')
        body, digest = self.wire(method, path, payload)
        if self.approved is not None and self.approved.get(self.step) != digest:
            return AIResult(ok=False, error_kind='approval_mismatch', error_message=f'{self.step}: 승인한 요청 해시와 다름 — 전송하지 않음')
        key = self.key()
        if not key:
            return AIResult(ok=False, error_kind='auth', error_message='API 키가 입력되지 않아 전송하지 않았습니다.')
        entry = {'step': self.step, 'model': self.model, 'method': method, 'url': HOST + path,
                 'request_sha256': digest, 'request_bytes': len(body or b''),
                 'started_at': datetime.now().isoformat(timespec='seconds')}
        self.calls += 1
        self.log.append(entry)
        start = time.monotonic()
        try:
            status, raw = self._transport(method, HOST + path, key, body, min(timeout or self.timeout, self.timeout))
        except (TimeoutError, socket.timeout):
            status, raw, kind = None, b'', 'timeout'
        except urllib.error.URLError as ex:
            status, raw = None, b''
            kind = 'timeout' if isinstance(ex.reason, (TimeoutError, socket.timeout)) else 'network'
        except OSError:
            status, raw, kind = None, b'', 'network'
        elapsed = round(time.monotonic() - start, 2)
        entry.update(elapsed_s=elapsed, http_status=status)
        if status is None:
            entry['error_kind'] = kind
            return AIResult(ok=False, error_kind=kind, elapsed_s=elapsed, model=self.model, error_message=kind)
        text = raw.decode('utf-8', 'replace').replace(key, '[REDACTED]')
        self.last_raw = text
        try:
            obj = json.loads(text)
        except ValueError:
            obj = None
        if status != 200:
            err = obj.get('error', obj) if isinstance(obj, dict) else {'body_preview': text[:300]}
            entry['error_kind'] = classify(status, err)
            detail = {k: str(err[k]).replace(key, '[REDACTED]')[:300] for k in ('code', 'status', 'message')
                      if isinstance(err, dict) and k in err}
            entry['error'] = detail
            return AIResult(ok=False, error_kind=entry['error_kind'], http_status=status, elapsed_s=elapsed, model=self.model,
                            error_message=(detail.get('message') or detail.get('status') or text[:300]))
        return status, obj, text, elapsed

    def get_model(self):
        self.step = 'connect'
        got = self._call('GET', self.model, None, timeout=30)
        if isinstance(got, AIResult):
            return got
        _, obj, text, elapsed = got
        if not isinstance(obj, dict) or obj.get('name') != f'models/{self.model}':
            self.log[-1]['error_kind'] = 'invalid_response'
            return AIResult(ok=False, error_kind='invalid_response', http_status=200, elapsed_s=elapsed, model=self.model)
        info = {k: obj.get(k) for k in ('name', 'version', 'inputTokenLimit', 'outputTokenLimit', 'supportedGenerationMethods', 'thinking')}
        return AIResult(ok=True, http_status=200, content=json.dumps(info, ensure_ascii=False), elapsed_s=elapsed, model=self.model)

    def body_for(self, parts, system=None, schema=None, max_tokens=32768):
        """generateContent request body (REST reference: contents, systemInstruction, generationConfig)."""
        config = {'responseMimeType': 'application/json', 'maxOutputTokens': max_tokens}
        if schema:
            config['responseJsonSchema'] = gemini_schema(schema)
        if self.thinking:
            config['thinkingConfig'] = {'thinkingLevel': self.thinking.upper()}  # REST enum MINIMAL/LOW/MEDIUM/HIGH
        body = {'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': config}
        if system:
            body['systemInstruction'] = {'parts': [{'text': system}]}
        return body

    def text_payload(self, messages, schema, max_tokens):
        system = '\n'.join(m['content'] for m in messages if m['role'] == 'system') or None
        user = '\n'.join(m['content'] for m in messages if m['role'] != 'system')
        return self.body_for([{'text': user}], system, schema, max_tokens)

    def generate(self, parts, system=None, schema=None, max_tokens=32768, timeout=None):
        return self.post(self.body_for(parts, system, schema, max_tokens), timeout)

    def post(self, body, timeout=None):
        got = self._call('POST', self.model + ':generateContent', body, timeout)
        if isinstance(got, AIResult):
            return got
        _, obj, text, elapsed = got
        entry = self.log[-1]
        try:
            usage = {USAGE[k]: v for k, v in (obj.get('usageMetadata') or {}).items() if k in USAGE and type(v) is int}
            entry['usage'] = usage
            block = (obj.get('promptFeedback') or {}).get('blockReason')
            if block:
                block = str(block).replace(self.key(), '[REDACTED]')
                entry['error_kind'] = 'invalid_response'
                return AIResult(ok=False, error_kind='invalid_response', http_status=200, finish_reason=f'blocked:{block}',
                                usage=usage, elapsed_s=elapsed, model=self.model, error_message=f'입력 차단 {block}')
            cand, = obj['candidates']
            finish = cand.get('finishReason', 'FINISH_REASON_UNSPECIFIED')
            content = ''.join(p['text'] for p in cand['content']['parts'] if isinstance(p.get('text'), str) and not p.get('thought'))
        except (ValueError, KeyError, TypeError, AttributeError):
            entry['error_kind'] = 'invalid_response'
            return AIResult(ok=False, error_kind='invalid_response', http_status=200, elapsed_s=elapsed, model=self.model)
        entry['finish_reason'] = finish
        key = self.key()
        version = obj.get('modelVersion')
        if (key in content or not isinstance(finish, str) or key in finish
                or version is not None and (not isinstance(version, str) or key in version)):
            return AIResult(ok=False, error_kind='invalid_response', http_status=200, error_message='invalid response metadata or content')
        return AIResult(ok=True, http_status=200, finish_reason={'STOP': 'stop', 'MAX_TOKENS': 'length'}.get(finish, finish.lower()),
                        content=content, usage=usage, elapsed_s=elapsed, model=version or self.model)

    def send(self, request):
        """ai_assist Provider entry point (text step): system + user messages, optional JSON schema."""
        self.step = 'text'
        return self.post(self.text_payload(request.messages, request.response_schema, request.max_tokens), request.read_timeout)


# ---------------------------------------------------------------- steps

def page_png(doc, page, dpi=200):
    return doc[page - 1].get_pixmap(dpi=dpi).tobytes('png')


def page_pdf(doc, page):
    one = fitz.open()
    one.insert_pdf(doc, from_page=page - 1, to_page=page - 1)
    one.set_metadata({})  # no creation date and no new /ID: the same page gives the same bytes and hash every run
    data = one.tobytes(garbage=3, deflate=True, no_new_id=True)
    one.close()
    return data


def preview_body(body):
    """Request body for review: inline base64 replaced by its length and the media SHA-256."""
    out = json.loads(json.dumps(body))
    for part in out['contents'][0]['parts']:
        if 'inlineData' in part:
            raw = base64.b64decode(part['inlineData']['data'])
            part['inlineData']['data'] = (f"<base64 {len(part['inlineData']['data'])}자 · 원본 {len(raw)} bytes · "
                                          f"sha256 {hashlib.sha256(raw).hexdigest()}>")
    return out


def media_parts(kind, data):
    mime = 'image/png' if kind == 'image' else 'application/pdf'
    return [{'text': READ_PROMPT}, {'inlineData': {'mimeType': mime, 'data': base64.b64encode(data).decode('ascii')}}]


def reader_cells(parsed, page):
    cells, notes = [], []
    for ti, t in enumerate(parsed.get('tables', [])):
        for ci, c in enumerate(t.get('cells', [])):
            cells.append({'row': c.get('row') or [], 'col': c.get('col') or [], 'value': c.get('value', ''),
                          'unit': c.get('unit') or None, 'page': page, 'id': f't{ti + 1}c{ci + 1}'})
    notes = [{'text': n, 'page': page} for n in parsed.get('notes', []) if isinstance(n, str)]
    return cells, notes

VERIFIED = {'gemini-3.5-flash-lite': '2026-11-30 진단 실호출 8회 통과(연결·텍스트·이미지·PDF, TASK-008B)'}  # others: not tested
