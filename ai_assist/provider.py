"""Provider-neutral request/result types, strict response parsing and a mock provider (D45).

A provider turns an AIRequest into an AIResult and never raises for HTTP or transport failures;
it reports a normalized error_kind instead. Nothing here retries automatically.
"""
from __future__ import annotations
import json, re, time
from dataclasses import dataclass, field

ERROR_KINDS = {
    'auth': '인증 실패(키 확인·재발급)',
    'quota_exhausted': '사용자 한도 소진',
    'rate_limited': '요청 간격 한도',
    'server_busy': 'AI 서버 혼잡',
    'bad_request': '요청 형식 오류',
    'context_overflow': '입력 길이 초과',
    'server_error': 'AI 서버 오류',
    'timeout': '응답 시간 초과',
    'network': '네트워크 오류',
    'invalid_response': '응답 본문 해석 불가',
    'truncated': '응답 잘림',
    'invalid_json': '비정상 JSON',
    'transport_unavailable': '전송 모듈 없음',
}


@dataclass
class AIRequest:
    messages: list
    max_tokens: int = 32768
    effort: str = 'high'
    response_schema: dict | None = None      # optional server-side json_schema enforcement
    read_timeout: float = 900.0


@dataclass
class AIResult:
    ok: bool
    error_kind: str | None = None
    http_status: int | None = None
    finish_reason: str | None = None
    content: str | None = None
    reasoning_chars: int | None = None
    usage: dict = field(default_factory=dict)
    limits: dict = field(default_factory=dict)
    request_id: str | None = None
    elapsed_s: float | None = None
    model: str | None = None
    error_message: str | None = None


class Provider:
    name = 'abstract'
    model = ''

    def send(self, request: AIRequest) -> AIResult:  # pragma: no cover - interface
        raise NotImplementedError

    def request_body(self, request: AIRequest) -> dict:
        """The provider-specific request the person approves (hashed as shown). Default: chat-completions form with
        the model name, as EXAONE and the offline providers have always used, so their approved hashes are unchanged."""
        from .exaone import request_body
        return request_body(self.model, request)


THINK = re.compile(r'</?think>', re.I)


def strict_parse(content, finish_reason='stop'):
    """Accept exactly one JSON object (surrounding whitespace allowed). Return (obj, problems).

    No repair: code fences, reasoning tags, extra objects or truncated output make the response
    unusable. In particular the last object of a malformed body is never picked out (GPT1 decision).
    """
    problems = []
    if finish_reason == 'length':
        problems.append('truncated')
    elif finish_reason not in ('stop', None):
        problems.append(f'finish_reason:{finish_reason}')
    if not isinstance(content, str) or not content.strip():
        return None, problems + ['empty_content']
    if THINK.search(content):
        problems.append('reasoning_tag')
    s = content.strip()
    if s.startswith('```'):
        problems.append('code_fence')
    dec, values, i = json.JSONDecoder(), 0, 0
    while i < len(s):
        j = s.find('{', i)
        if j < 0:
            break
        try:
            _, end = dec.raw_decode(s, j)
            values += 1
            i = end
        except ValueError:
            i = j + 1
    if values > 1:
        problems.append('multiple_json_values')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate key')
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError('non-finite number')

    try:
        obj = json.loads(s, object_pairs_hook=unique, parse_constant=invalid_constant)
    except ValueError:
        return None, problems + ['invalid_json']
    if not isinstance(obj, dict):
        return None, problems + ['not_object']
    return (None if problems else obj), problems


class MockProvider(Provider):
    """Offline provider for tests and UI integration. `responder(request) -> AIResult` or a list."""
    name = 'mock'

    def __init__(self, responder, model='mock-model'):
        self.model = model
        self.calls = 0
        self.requests = []
        self._responder = responder

    def send(self, request):
        self.calls += 1
        self.requests.append(request)
        start = time.monotonic()
        r = self._responder(request) if callable(self._responder) else self._responder.pop(0)
        if r.elapsed_s is None:
            r.elapsed_s = round(time.monotonic() - start, 3)
        return r


def ok_result(content, usage=None, limits=None, finish='stop'):
    return AIResult(ok=True, http_status=200, finish_reason=finish, content=content,
                    usage=usage or {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0},
                    limits=limits or {}, request_id='mock', model='mock-model')
