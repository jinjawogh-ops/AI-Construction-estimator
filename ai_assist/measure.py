"""Prepare a v1 measurement, or send one approved body by its SHA-256."""
import argparse
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import time

from db_engine import seed
from material_engine import connect
from .exaone import ExaoneProvider
from .guard import payload_hash, wire_bytes
from .runner import AIConfig, AIAssistant

CASES = {
    'insulation': ('배관보온 해체 100A 20m', [(978,'4-1-4')]),
    'joint': ('익스팬션조인트 교체 300A 2개', [(732,'5-3-1'),(791,'13-1-4'),(979,'4-1-7')]),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=CASES)
    parser.add_argument('--pdf', required=True, type=Path)
    parser.add_argument('--send-approved-sha256')
    args = parser.parse_args()
    folder = Path(__file__).resolve().parents[1] / 'private' / 'task003b_approval'
    folder.mkdir(parents=True, exist_ok=True)
    db, index = folder/'measurement.sqlite', folder/'search.sqlite'
    with closing(connect(db)) as con:
        seed(args.pdf, con, index)
    config = AIConfig(enabled=bool(args.send_approved_sha256), schema_mode='json_schema',
                      effort='low', max_tokens=8192)
    ai = AIAssistant(db,index,args.pdf,ExaoneProvider(),config)
    task, entries = CASES[args.case]
    prep = ai.context_for(task,entries,[entries[0][1]],focus_size=True)
    preview = prep['preview']
    if preview['guard_problems']:
        raise SystemExit('Outbound guard blocked preview')
    digest = payload_hash(prep['body'])
    path = folder / f'{args.case}_{digest}.json'
    body = wire_bytes(prep['body'])
    if args.send_approved_sha256 is None:
        path.write_bytes(body)
        print(args.case, digest, len(body), 'bytes; preview only')
        return
    if args.send_approved_sha256 != digest or path.read_bytes() != body:
        raise SystemExit('Approved body and regenerated request differ')
    job = ai.preview_job(prep)
    # Keep the raw provider result: a failed parse must stay analysable offline (TASK-002 lesson).
    received, send = [], ai.provider.send
    ai.provider.send = lambda request: received.append(send(request)) or received[-1]
    result = ai.send(job['job_id'], digest)
    if received:
        raw = folder / f"{args.case}_{digest[:12]}_{time.strftime('%Y%m%d_%H%M%S')}_response.json"
        with raw.open('x', encoding='utf-8') as f:  # never overwrite an earlier response
            json.dump(asdict(received[0]), f, ensure_ascii=False, indent=1)
        print('response saved:', raw.name)
    print(json.dumps({k:result.get(k) for k in ('state','status','error_kind','blocked_reason','draft_id')}))
    if result.get('status') != 'review_required':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
