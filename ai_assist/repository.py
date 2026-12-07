"""Additive SQLite storage for evidence, AI runs/drafts/validations, caches, condition schemas and reviews.

Never writes calculation_records (protected, immutable) and never relaxes its triggers. Unverified AI
drafts reuse the existing ai_drafts table (status 'unverified' only). Review results are stored in
reviewed_rules with calculation_enabled fixed to 0: applying them to calculations is TASK-004.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from db_engine import dumps, store_draft
from .completeness import status_of

SCHEMA = '''
CREATE TABLE IF NOT EXISTS evidence_sections (
    document_hash TEXT NOT NULL, code TEXT NOT NULL, start_page INTEGER NOT NULL, extractor TEXT NOT NULL,
    title TEXT NOT NULL, excerpt_sha256 TEXT NOT NULL, section_json TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(document_hash, code, start_page, extractor));
CREATE TABLE IF NOT EXISTS evidence_items (
    document_hash TEXT NOT NULL, evidence_id TEXT NOT NULL, extractor TEXT NOT NULL, code TEXT NOT NULL,
    start_page INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('cell','note')), item_json TEXT NOT NULL,
    PRIMARY KEY(document_hash, evidence_id, extractor));
CREATE TABLE IF NOT EXISTS ai_runs (
    run_id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, local_date TEXT NOT NULL, provider TEXT NOT NULL,
    model TEXT NOT NULL, effort TEXT, prompt_version TEXT NOT NULL, schema_mode TEXT NOT NULL,
    cache_key TEXT NOT NULL, document_hash TEXT NOT NULL, payload_sha256 TEXT NOT NULL, payload_chars INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('received','analysis_failed')), error_kind TEXT, http_status INTEGER,
    finish_reason TEXT, usage_json TEXT, limits_json TEXT, request_id TEXT, elapsed_s REAL, problems_json TEXT,
    draft_id INTEGER REFERENCES ai_drafts(draft_id));
CREATE TABLE IF NOT EXISTS ai_cache (
    cache_key TEXT PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES ai_runs(run_id),
    draft_id INTEGER NOT NULL REFERENCES ai_drafts(draft_id), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ai_validations (
    validation_id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL REFERENCES ai_drafts(draft_id),
    validator_version TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('evidence_failed','review_required')),
    findings_json TEXT NOT NULL, local_findings_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS condition_schemas (
    schema_id INTEGER PRIMARY KEY, document_hash TEXT NOT NULL, code TEXT NOT NULL, revision TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('verified','draft')), source TEXT NOT NULL, payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL, UNIQUE(document_hash, code, revision));
CREATE TRIGGER IF NOT EXISTS condition_schema_verified_update BEFORE UPDATE ON condition_schemas
WHEN OLD.status='verified' BEGIN SELECT RAISE(ABORT,'verified condition schemas are immutable'); END;
CREATE TRIGGER IF NOT EXISTS condition_schema_verified_delete BEFORE DELETE ON condition_schemas
WHEN OLD.status='verified' BEGIN SELECT RAISE(ABORT,'verified condition schemas are immutable'); END;
CREATE TABLE IF NOT EXISTS rule_reviews (
    review_id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL REFERENCES ai_drafts(draft_id),
    validation_id INTEGER NOT NULL REFERENCES ai_validations(validation_id), reviewer TEXT NOT NULL CHECK(length(trim(reviewer))>0),
    decision TEXT NOT NULL CHECK(decision IN ('approved','rejected','needs_changes')),
    checked_json TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviewed_rules (
    reviewed_rule_id INTEGER PRIMARY KEY, review_id INTEGER NOT NULL UNIQUE REFERENCES rule_reviews(review_id),
    draft_id INTEGER NOT NULL REFERENCES ai_drafts(draft_id), document_hash TEXT NOT NULL, codes_json TEXT NOT NULL,
    payload_json TEXT NOT NULL, status TEXT NOT NULL CHECK(status='reviewed_verified'),
    calculation_enabled INTEGER NOT NULL CHECK(calculation_enabled=0), created_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS reviewed_rules_immutable_update BEFORE UPDATE ON reviewed_rules
BEGIN SELECT RAISE(ABORT,'reviewed rules are immutable; create a new review'); END;
CREATE TRIGGER IF NOT EXISTS reviewed_rules_immutable_delete BEFORE DELETE ON reviewed_rules
BEGIN SELECT RAISE(ABORT,'reviewed rules are immutable'); END;
'''

STATES = {'analysis_failed': '분석 실패', 'unverified_draft': '미검증 AI 초안', 'evidence_failed': '근거 검증 실패',
          'completeness_failed': '완전성 검증 실패(필수 항목 누락)',
          'review_required': '검토 필요', 'reviewed_verified': '사람 검토 및 규칙 검증 완료'}


def now():
    return datetime.now(timezone.utc).isoformat()


def local_date():
    return datetime.now().date().isoformat()


def init(con):
    con.executescript(SCHEMA)
    return con


# ---------------------------------------------------------------- evidence (local excerpt reuse)

def load_section(con, doc_hash, code, start_page, extractor):
    r = con.execute('SELECT section_json FROM evidence_sections WHERE document_hash=? AND code=? AND start_page=? AND extractor=?',
                    (doc_hash, code, start_page, extractor)).fetchone()
    if not r:
        return None
    items = [json.loads(x[0]) for x in con.execute(
        'SELECT item_json FROM evidence_items WHERE document_hash=? AND code=? AND start_page=? AND extractor=? ORDER BY rowid',
        (doc_hash, code, start_page, extractor))]
    return json.loads(r[0]), items


def save_section(con, section, items):
    with con:
        con.execute('INSERT OR IGNORE INTO evidence_sections VALUES (?,?,?,?,?,?,?,?)',
                    (section['document_hash'], section['code'], section['start_page'], section['extractor'],
                     section['title'], section['excerpt_sha256'], dumps(section), now()))
        con.executemany('INSERT OR IGNORE INTO evidence_items VALUES (?,?,?,?,?,?,?)',
                        [(section['document_hash'], f"{section['start_page']}:{e['evidence_id']}", section['extractor'], section['code'],
                          section['start_page'], e['kind'], dumps(e)) for e in items])


def evidence_lookup(con, doc_hash, evidence_ids, pages, extractor):
    out = {}
    for eid in set(evidence_ids):
        r = con.execute('SELECT item_json FROM evidence_items WHERE document_hash=? AND evidence_id=? AND extractor=?', (doc_hash, f"{pages.get(eid.split(':')[0])}:{eid}", extractor)).fetchone()
        if r:
            out[eid] = json.loads(r[0])
    return out


# ---------------------------------------------------------------- runs, drafts, cache

def record_run(con, run):
    cols = ['created_at', 'local_date', 'provider', 'model', 'effort', 'prompt_version', 'schema_mode', 'cache_key',
            'document_hash', 'payload_sha256', 'payload_chars', 'status', 'error_kind', 'http_status', 'finish_reason',
            'usage_json', 'limits_json', 'request_id', 'elapsed_s', 'problems_json', 'draft_id']
    row = {'created_at': now(), **run}
    if 'local_date' not in row:
        row['local_date'] = local_date()
    for k in ('usage_json', 'limits_json', 'problems_json'):
        if not isinstance(row.get(k), (str, type(None))):
            row[k] = dumps(row[k])
    with con:
        return con.execute(f'INSERT INTO ai_runs({",".join(cols)}) VALUES ({",".join("?" * len(cols))})',
                           [row.get(c) for c in cols]).lastrowid


def reserve_run(con, run, daily_limit, total_limit=None, *, day=None):
    """Commit the attempt before network I/O. An interrupted attempt still counts after restart."""
    day = day or local_date()
    with con:
        con.execute('BEGIN IMMEDIATE')
        provider = run['provider']
        if (requests_today(con, provider, day) >= daily_limit
                or total_limit is not None and requests_today(con, day=day) >= total_limit):
            return None, 'local_daily_limit'
        limits, limit_day = last_limits(con, provider)
        if limit_day == day and limits.get('x-day-rate-limit-remaining') == 0:
            return None, 'quota_exhausted'
        return record_run(con, {**run, 'local_date': day, 'status': 'analysis_failed',
                                'error_kind': 'attempt_interrupted'}), None


def finish_run(con, run_id, result, error_kind=None, problems=()):
    with con:
        con.execute('UPDATE ai_runs SET status=?, error_kind=?, http_status=?, finish_reason=?, usage_json=?, limits_json=?, '
                    'request_id=?, elapsed_s=?, problems_json=? WHERE run_id=?',
                    ('analysis_failed' if error_kind else 'received', error_kind, result.http_status,
                     result.finish_reason, dumps(result.usage or {}), dumps(result.limits or {}),
                     result.request_id, result.elapsed_s, dumps(list(problems)), run_id))


def attach_draft(con, run_id, draft_id):
    with con:
        con.execute('UPDATE ai_runs SET draft_id=? WHERE run_id=? AND draft_id IS NULL', (draft_id, run_id))


def save_draft(con, doc_hash, payload):
    return store_draft(con, doc_hash, payload)  # existing function: status 'unverified', no promotion


def draft(con, draft_id):
    r = con.execute('SELECT * FROM ai_drafts WHERE draft_id=?', (draft_id,)).fetchone()
    return {**dict(r), 'payload': json.loads(r['payload_json'])} if r else None


def cache_get(con, key):
    r = con.execute('SELECT * FROM ai_cache WHERE cache_key=?', (key,)).fetchone()
    return dict(r) if r else None


def cache_put(con, key, run_id, draft_id):
    with con:  # replace: an entry the current checks reject must not block the newer validated draft
        con.execute('INSERT OR REPLACE INTO ai_cache VALUES (?,?,?,?)', (key, run_id, draft_id, now()))


def requests_today(con, provider=None, day=None):
    return count_attempts(con, provider, day or local_date())


def count_attempts(con, provider=None, day=None):
    """Count reserved attempts and completed calls, excluding legacy preflight failures."""
    return con.execute("SELECT COUNT(*) FROM ai_runs WHERE (? IS NULL OR local_date=?) AND (? IS NULL OR provider=?)"
                       " AND (http_status IS NOT NULL OR error_kind IS NULL OR error_kind NOT IN"
                       " ('auth','transport_unavailable','approval_mismatch','call_limit','settings_changed'))",
                       (day, day, provider, provider)).fetchone()[0]


def last_limits(con, provider):
    r = con.execute("SELECT limits_json, local_date FROM ai_runs WHERE provider=? AND limits_json IS NOT NULL"
                    " AND limits_json!='{}' ORDER BY run_id DESC LIMIT 1", (provider,)).fetchone()
    return (json.loads(r[0]), r[1]) if r else ({}, None)


# ---------------------------------------------------------------- validation and state

def save_validation(con, draft_id, version, status, findings, local_findings):
    # The table's CHECK predates 'completeness_failed'; it is stored as evidence_failed and re-derived on load.
    status = 'evidence_failed' if status == 'completeness_failed' else status
    with con:
        return con.execute('INSERT INTO ai_validations(draft_id,validator_version,status,findings_json,local_findings_json,created_at) VALUES (?,?,?,?,?,?)',
                           (draft_id, version, status, dumps(findings), dumps(local_findings), now())).lastrowid


def latest_validation(con, draft_id):
    r = con.execute('SELECT * FROM ai_validations WHERE draft_id=? ORDER BY validation_id DESC LIMIT 1', (draft_id,)).fetchone()
    if not r:
        return None
    findings = json.loads(r['findings_json'])
    status = status_of(findings) if r['status'] == 'evidence_failed' else r['status']
    return {**dict(r), 'status': status, 'findings': findings, 'local_findings': json.loads(r['local_findings_json'])}


def draft_state(con, draft_id):
    if con.execute('SELECT 1 FROM reviewed_rules WHERE draft_id=?', (draft_id,)).fetchone():
        return 'reviewed_verified'
    v = latest_validation(con, draft_id)
    return v['status'] if v else 'unverified_draft'


# ---------------------------------------------------------------- condition schemas

def save_schema(con, doc_hash, code, revision, status, source, payload):
    with con:
        con.execute('INSERT OR IGNORE INTO condition_schemas(document_hash,code,revision,status,source,payload_json,created_at) VALUES (?,?,?,?,?,?,?)',
                    (doc_hash, code, revision, status, source, dumps(payload), now()))
    r = con.execute('SELECT payload_json FROM condition_schemas WHERE document_hash=? AND code=? AND revision=?',
                    (doc_hash, code, revision)).fetchone()
    if json.loads(r[0]) != json.loads(dumps(payload)):
        raise ValueError('condition schema revision exists with different content; create a new revision')


def verified_schema(con, doc_hash, code):
    """Verified schemas are bound to the exact document hash: another PDF version never matches."""
    r = con.execute("SELECT * FROM condition_schemas WHERE document_hash=? AND code=? AND status='verified' ORDER BY schema_id DESC LIMIT 1",
                    (doc_hash, code)).fetchone()
    return {**dict(r), 'payload': json.loads(r['payload_json'])} if r else None


# ---------------------------------------------------------------- reviews

def save_review(con, draft_id, validation_id, reviewer, decision, checked, note):
    with con:
        return con.execute('INSERT INTO rule_reviews(draft_id,validation_id,reviewer,decision,checked_json,note,created_at) VALUES (?,?,?,?,?,?,?)',
                           (draft_id, validation_id, reviewer, decision, dumps(checked), note, now())).lastrowid


def save_reviewed_rule(con, review_id, draft_id, doc_hash, codes, payload):
    with con:
        return con.execute('INSERT INTO reviewed_rules(review_id,draft_id,document_hash,codes_json,payload_json,status,calculation_enabled,created_at) VALUES (?,?,?,?,?,?,?,?)',
                           (review_id, draft_id, doc_hash, dumps(codes), dumps(payload), 'reviewed_verified', 0, now())).lastrowid
