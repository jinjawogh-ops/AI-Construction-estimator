"""Check saved TASK-002 responses (old output format) with the TASK-003 gates, for failure-case tests.

Old drafts have no evidence IDs, so none of them can ever reach 'review_required'. The adapter only
reports what the new gates detect: format failures, missing candidate judgments, output adjustments
classified as surcharges, options mixing '해당 없음' with '확인 필요', and absent evidence IDs.
A malformed body is never repaired (no last-object extraction).
"""
from __future__ import annotations
import json
from .provider import strict_parse
from .rules import classify_note
from .validator import option_flags

COMMON = ('1-4-2', '1-4-3')


def supplied_codes(report):
    return [s['code'] for s in report.get('request', {}).get('sources', []) if s['code'] not in COMMON]


def evaluate_legacy(report):
    out = {'case': report.get('case'), 'http_status': report.get('http_status'), 'findings': []}
    def add(code, msg):
        out['findings'].append({'code': code, 'message': msg})
    if report.get('http_status') != 200:
        out['status'] = 'analysis_failed'
        add('http_error', f"HTTP {report.get('http_status')} {(report.get('error') or {}).get('code', '')}")
        return out
    parsed, problems = strict_parse(report.get('content'), report.get('finish_reason'))
    if parsed is None:
        out['status'] = 'analysis_failed'
        out['format_problems'] = problems
        return out
    judged = [c.get('code') for c in parsed.get('candidates', []) if isinstance(c, dict)]
    for code in supplied_codes(report):
        if code not in judged:
            add('candidate_missing', f'{code} 판정 누락')
    for s in parsed.get('surcharge_candidates', []) or []:
        k = classify_note(f"{s.get('condition', '')} {s.get('rate', '')}")
        if k['kind'] == 'multiply_daily_output':
            add('rule_kind_mismatch', f"{s.get('code')}: 시공량 보정({k['multiplier']}배)을 품 할증 후보로 분류")
    for q in parsed.get('questions', []) or []:
        if any(n and u for n, u in (option_flags(o) for o in q.get('options', []) if isinstance(o, str))):
            add('none_unknown_mixed', f"{q.get('id')}: '해당 없음'과 '확인 필요/미확인'을 한 선택지로 합침")
    if not any('evidence_ids' in c for c in parsed.get('candidates', []) if isinstance(c, dict)):
        add('evidence_ids_missing', '근거 ID 인용 없음(구 형식): 셀 단위 근거 검증 불가')
    out['status'] = 'evidence_failed' if out['findings'] else 'review_required'
    return out


def load(path):
    return json.loads(open(path, encoding='utf-8').read())
