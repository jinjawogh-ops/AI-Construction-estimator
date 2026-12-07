"""Outbound data guard: generalized task text, blocked-content scan and confirmation hash.

The user's free text is never forwarded as-is. Only terms that also occur in the public titles of the
locally selected standards, work-phase words, sizes and quantities survive generalization. The final
payload is scanned again before it can be sent, and sending requires the hash shown in the preview.
"""
from __future__ import annotations
import hashlib, json, re
from pathlib import Path
from .evidence import compact

PHASES = ('설치', '해체', '철거', '교체', '이설', '보수', '신설', '취부', '재사용')
BLOCK = {
    'windows_path': r'[A-Za-z]:[\\/]',
    'users_dir': r'(?i)users[\\/]|appdata',
    'email': r'[\w.+-]+@[\w-]+\.[A-Za-z]{2,}',
    'key_like': r'(?i)\bapi[_-]?key\b|\bbearer\s+\S|\bsk-[A-Za-z0-9]{8,}',
    'local_file': r'(?i)\.(sqlite|db|xlsx|xlsm|xls|csv)\b',
    'company_site': r'발전소|발전본부|사업소|본부|호기',  # generic; site/company names come from a local file
    'equipment_tag': r'\b[A-Z]{1,4}-\d{2,5}[A-Z]?\b',
    'money': r'\d[\d,]*\s*원(?![가-힣])',
    'phone_or_id': r'\b\d{2,4}-\d{3,4}-\d{4}\b',
}
LOCAL_TERMS = Path(__file__).resolve().parents[1] / 'private' / 'guard_terms.txt'  # Git-ignored, one term per line


def _local_terms():
    """Site, company or person names kept out of the source code (never committed)."""
    try:
        return [t.strip() for t in LOCAL_TERMS.read_text(encoding='utf-8').splitlines() if t.strip() and not t.startswith('#')]
    except OSError:
        return []


if _local_terms():
    BLOCK['local_terms'] = '|'.join(re.escape(t) for t in _local_terms())
SIZE_TOKEN = re.compile(r'^(?:\d+(?:\.\d+)?\s*(?:A|mm|㎜|m|㎡|m2|개|EA|ea|대|본|조)|[øØ]\s*\d+(?:\.\d+)?)$')
MAX_CHARS = 30000


def generalize_task(work_name, titles, quantity=None, unit=None):
    """Keep only public vocabulary (words found in the candidate standard titles), phases and sizes."""
    vocab = compact(' '.join(titles))
    kept, dropped = [], []
    for raw in re.split(r'[\s,()/+·:;]+', work_name or ''):
        tok = raw.strip()
        if not tok:
            continue
        c = compact(tok).replace('익스펜션', '익스팬션')
        if SIZE_TOKEN.match(tok) or any(compact(p) == c for p in PHASES):
            kept.append(tok)
        elif len(c) >= 2 and c in vocab:
            kept.append(tok.replace('익스펜션', '익스팬션'))
        else:
            dropped.append(tok)
    if (re.fullmatch(r'[0-9]{1,9}(?:[.][0-9]{1,6})?', str(quantity))
            and unit in ('m', '㎡', 'm2', '개', 'EA', '대', '본', '조') and f'{quantity}{unit}' not in kept):
        kept.append(f'{quantity}{unit}')
    return {'text': ' '.join(kept), 'kept': kept, 'dropped_count': len(dropped)}


def scan(text, keys=None):
    return {k: len(re.findall(p, text)) for k, p in BLOCK.items() if (keys is None or k in keys) and re.search(p, text)}


# Leak patterns apply to the whole payload. Context patterns (site, tag, money, phone) apply only to the
# user-derived task text, because public standard excerpts legitimately contain codes such as 'KS F-2535'.
LEAK = ('windows_path', 'users_dir', 'email', 'key_like', 'local_file')


def check_payload(messages, allowed_roles=('system', 'user')):
    problems = []
    if [m.get('role') for m in messages] != list(allowed_roles):
        problems.append('unexpected_roles')
    joined = '\n'.join(str(m.get('content', '')) for m in messages)
    if len(joined) > MAX_CHARS:
        problems.append(f'payload_too_large:{len(joined)}')
    problems += [f'blocked:{k}' for k in scan(joined, LEAK)]
    return problems


def wire_bytes(body):
    return json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')


def payload_hash(body):
    return hashlib.sha256(wire_bytes(body)).hexdigest()


def request_hash(method, url, body):
    return hashlib.sha256(f'{method} {url}\n'.encode('utf-8') + (body or b'')).hexdigest()
