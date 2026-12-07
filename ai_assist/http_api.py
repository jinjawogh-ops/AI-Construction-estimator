"""UI integration interface: same contract as local_app.dispatch(server, path, data) for /api/ai/* routes.

The localhost session guard is applied by local_app before dispatch. Return the exact UTF-8
serialization for explicit review. Only the server process selects the provider and call limit.
"""
from __future__ import annotations
import json
from .guard import wire_bytes


def _js(v, status=200):
    return json.dumps(v, ensure_ascii=False, allow_nan=False, default=str).encode('utf-8'), status, 'application/json; charset=utf-8', None


def ai_dispatch(server, path, data):
    ai = getattr(server, 'ai', None)
    if ai is None:
        return _js({'error': 'AI 분석 기능이 꺼져 있습니다. 로컬 검색과 계산은 그대로 사용할 수 있습니다.'}, 503)
    try:
        if path in ('/api/ai/analyze', '/api/ai/recommend'):
            result = (ai.recommend(data.get('work_name'), data.get('document_hash'),
                                   data.get('hint', ''), data.get('work_target'))
                      if path == '/api/ai/recommend' else ai.analyze(data.get('item') or {}))
            if result.get('preview'):
                preview = result['preview']
                result['wire_text'] = preview.pop('wire_body', None)
                if result['wire_text'] is None:
                    result['wire_text'] = wire_bytes(preview['body']).decode('utf-8')
                result['daily_limit'] = ai.config.daily_limit
                result['provider'] = {'name': ai.provider.name, 'model': ai.provider.model, 'url': getattr(ai.provider, 'url', None),
                                      'schema_mode': preview['schema_mode'], 'effort': preview['effort'],
                                      'max_tokens': preview.get('max_tokens', ai.config.max_tokens)}
            return _js(result)
        if path == '/api/ai/send':
            return _js(ai.send(str(data.get('job_id', '')), str(data.get('confirm_sha256', '')), wait=bool(data.get('wait', False))))
        if path == '/api/ai/status':
            return _js(ai.status(str(data.get('job_id', ''))))
        if path == '/api/ai/review':
            return _js(ai.review(data.get('draft_id'), data.get('reviewer'), data.get('decision'),
                                 data.get('checked_evidence_ids') or [], data.get('note') or ''))
    except ValueError as ex:
        return _js({'error': str(ex)[:500]}, 400)
    return _js({'error': 'not found'}, 404)
