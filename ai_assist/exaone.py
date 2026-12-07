"""LG EXAONE provider (OpenAI-compatible chat completions), reusing the TASK-002 live-verified handling.

Verified on 2026-11-28/29: Bearer auth, x-{second,minute,day}-rate-limit(-remaining) headers, x-request-id,
content may start with '\\n\\n', reasoning in reasoning_content, error bodies in OpenAI form
({'error': {code,type,message}}) although the docs describe result_code/description, and two kinds of 429
(user quota vs. 'service is busy, too many concurrent requests').
The key is read at call time from a callable; it is never stored on the object, logged or returned.
"""
from __future__ import annotations
import getpass, re, sys, time
from .guard import request_hash, wire_bytes
from .provider import AIResult, Provider

API_URL = 'https://api.exaone.ai/v1/chat/completions'
MODEL = 'k-exaone_v2.5'
LIMIT_HEADER = re.compile(r'x-(second|minute|day)-rate-limit(-remaining)?|retry-after(-ms)?', re.I)
USAGE_KEYS = ('prompt_tokens', 'completion_tokens', 'total_tokens', 'reasoning_tokens')


def env_or_hidden_key():
    """Hidden console prompt only. Never a file, DB or browser."""
    key = ''
    if not key and sys.stdin and sys.stdin.isatty():
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            key = getpass.getpass('EXAONE API key (hidden, not saved): ').strip()
    return key


def classify(status, err, limits):
    msg = ' '.join(str(err.get(k, '')) for k in ('code', 'type', 'message', 'description', 'result_code')).lower()
    if status in (401, 403):
        return 'auth'
    if status == 429:
        if limits.get('x-day-rate-limit-remaining') == 0:
            return 'quota_exhausted'
        if 'concurrent' in msg or 'busy' in msg:
            return 'server_busy'
        if limits.get('x-second-rate-limit-remaining') == 0 or limits.get('x-minute-rate-limit-remaining') == 0:
            return 'rate_limited'
        return 'server_busy' if limits else 'rate_limited'
    if status == 400 and ('context' in msg or 'token' in msg or 'length' in msg):
        return 'context_overflow'
    if status in (400, 404, 422):
        return 'bad_request'
    if status >= 500:
        return 'server_error'
    return 'bad_request'


def request_body(model, request):
    body = {'model': model, 'messages': request.messages, 'max_tokens': request.max_tokens,
            'reasoning_effort': request.effort, 'stream': False}
    if request.response_schema:
        body['response_format'] = {'type': 'json_schema',
                                   'json_schema': {'name': 'standard_analysis', 'strict': True,
                                                   'schema': request.response_schema}}
    return body


class ExaoneProvider(Provider):
    name = 'exaone'

    def __init__(self, key_source=env_or_hidden_key, model=MODEL, url=API_URL, transport=None):
        if url != API_URL:
            raise ValueError('공식 EXAONE 주소만 허용합니다.')
        self.model = model
        self.url = url
        self._key_source = key_source
        self._transport = transport  # callable(url, headers, json, timeout) -> response; default requests.post
        self._approved_sha256 = None

    def __repr__(self):
        return f'ExaoneProvider(model={self.model!r})'

    def _post(self, headers, body, timeout):
        if self._transport is not None:
            return self._transport(self.url, headers=headers, json=body, timeout=timeout)
        import requests  # lazy: the local app works without it
        return requests.post(self.url, headers={**headers, 'Content-Type':'application/json'}, data=wire_bytes(body), allow_redirects=False, timeout=timeout)

    def key(self):
        return self._key_source()

    def approval_wire(self, request):
        body = wire_bytes(request)
        return body, request_hash('POST', self.url, body)

    def approve_wire(self, digest):
        self._approved_sha256 = digest

    def send(self, request):
        key = self.key()
        if not key:
            return AIResult(ok=False, error_kind='auth', error_message='API 키가 입력되지 않아 전송하지 않았습니다.')
        body = request_body(self.model, request)
        if self._approved_sha256 is not None and self.approval_wire(body)[1] != self._approved_sha256:
            return AIResult(ok=False, error_kind='approval_mismatch', error_message='승인한 요청 해시와 다릅니다.')
        start = time.monotonic()
        try:
            resp = self._post({'Authorization': 'Bearer ' + key}, body, (10, request.read_timeout))
        except ImportError:
            return AIResult(ok=False, error_kind='transport_unavailable', error_message='requests 패키지가 없습니다.')
        except Exception as ex:  # requests exceptions without importing requests at module load
            name = type(ex).__name__
            kind = 'timeout' if 'Timeout' in name else 'network'
            return AIResult(ok=False, error_kind=kind, elapsed_s=round(time.monotonic() - start, 2), error_message=name)
        elapsed = round(time.monotonic() - start, 2)
        limits = {k.lower(): int(v) for k, v in resp.headers.items()
                  if LIMIT_HEADER.fullmatch(k) and re.fullmatch(r'[0-9]{1,16}', str(v))}
        rid = resp.headers.get('x-request-id', '')
        rid = rid if re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', rid or '') and key not in rid else None
        if resp.status_code != 200:
            err = {}
            try:
                b = resp.json()
                src = b.get('error') if isinstance(b.get('error'), dict) else b
                err = {k: str(src[k]).replace(key, '[REDACTED]')[:300] for k in ('code', 'type', 'message', 'result_code', 'description')
                       if isinstance(src.get(k), (str, int))}
            except Exception:
                err = {'body_preview': (resp.text or '').replace(key, '[REDACTED]')[:300]}
            return AIResult(ok=False, error_kind=classify(resp.status_code, err, limits), http_status=resp.status_code,
                            limits=limits, request_id=rid, elapsed_s=elapsed,
                            error_message=(err.get('message') or err.get('description') or err.get('body_preview') or '')[:300])
        try:
            obj = resp.json()
            choice = obj['choices'][0]
            msg = choice['message']
            usage = obj.get('usage') or {}
            content = msg.get('content')
            finish, model = choice.get('finish_reason'), obj.get('model')
            if any(v is not None and (not isinstance(v, str) or key in v) for v in (content, finish, model)):
                return AIResult(ok=False, error_kind='invalid_response', http_status=200, error_message='invalid response metadata or content')
            reasoning = msg.get('reasoning_content')
            return AIResult(ok=True, http_status=200, finish_reason=finish, content=content,
                            reasoning_chars=len(reasoning) if isinstance(reasoning, str) else None,
                            usage={k: usage[k] for k in USAGE_KEYS if type(usage.get(k)) is int}, limits=limits,
                            request_id=rid, elapsed_s=elapsed, model=model)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return AIResult(ok=False, error_kind='invalid_response', http_status=200, limits=limits, request_id=rid,
                            elapsed_s=elapsed)
