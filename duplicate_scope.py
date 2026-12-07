"""Review exact repeated measured work before aggregating its labor."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import re

from work_intent import compact


MESSAGE = '동일 작업·적용 조건·실측 물량의 품이 있습니다. 중복이면 수정·삭제하고, 별도 작업이면 각 위치 또는 부재를 확인하세요.'
PLANT_MESSAGE = ('13-1-1 [주]①·②는 밸브 취부와 배관 지지 작업을 포함합니다. 같은 구간에서 포함된 작업은 한 번만 계상하세요. '
                 '별도 구간이면 두 품의 배관 구간 식별자를 입력하세요. 현장 제작·설치 PIPE RACK은 [주]②의 별도 계상 대상입니다.')
NET_MESSAGE = ('비계 기본품에 비계주위 보호망이 포함되어 있습니다. 같은 범위에 2-8-8을 다시 계상하지 마세요. '
               '별도 보호망 구간이면 두 품의 서로 다른 시공 위치·부재를 입력하세요.')


def fingerprint(item):
    return sha256(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def reviews(value):
    if not isinstance(value, dict) or len(value) > 200 or any(
        not re.fullmatch(r'[a-f0-9]{64}', key) or not isinstance(ref, str) or len(ref) > 160
        for key, ref in value.items()
    ):
        raise ValueError('중복 검토 기록 형식 오류')
    return value


def inspect(evaluated, saved):
    groups = defaultdict(list)
    for i, item, name, result in evaluated:
        if not result or not result['resources']:
            continue
        # Resource quantities are already converted to their rule units. Evidence cells
        # distinguish different specifications and table columns without using money.
        rows = frozenset(
            (r['phase'], r['quantity_unit'], Decimal(r['quantity']), fingerprint([r.get('source_cell'),r.get('output_cell')]))
            for r in result['resources']
        )
        key = (re.sub(r'[(),·]', '', compact(name)), result['division'], result.get('rule_key') or result['code'], rows)
        groups[key].append((i, item, name))
    output = []
    def review(group, message, pair=False, rack=False, net_base_count=0):
        members=[]
        keys=[item.get('duplicate_signature') or fingerprint([i,item]) for i,item,_ in group]
        for (i,item,name),key in zip(group,keys,strict=True):
            if pair:
                key=fingerprint(['13-1-1 [주]①②',keys,key])
            elif net_base_count:
                key=fingerprint(['비계주위 보호망',keys,key])
            members.append({'item':i,'work_name':name,'signature':key,'reference':saved.get(key,'').strip()})
        references=[re.sub(r'[\W_]+','',compact(m['reference'])) for m in members]
        valid=all(len(ref)>=2 and ref not in ('확인필요','미확정','미확인','동일','같음','unknown') for ref in references)
        disjoint = (set(references[:net_base_count]).isdisjoint(references[net_base_count:]) if net_base_count
                    else rack or len(set(references))==len(members))
        return {'members':members,'confirmed':valid and disjoint,'message':message,'plant':pair,'field_rack':rack,
                **({'scaffold_net':True} if net_base_count else {})}
    for group in groups.values():
        if len(group)>=2:
            output.append(review(group,MESSAGE))
    installations=[(i,item,name,result['code']) for i,item,name,result in evaluated if result and
                   (result.get('division') or '').startswith('기계') and any(r['phase']=='install' for r in result['resources'])]
    for i,pipe,pipe_name,code in installations:
        if code!='13-1-1':
            continue
        for j,item,name,other in installations:
            target=compact(name)
            rack=bool(re.search(r'파이프랙|배관랙|piperack',target))
            support=bool(re.search(r'지지대|지지철물|브라켓|브래킷|행거|support',target))
            if other in ('5-1-1','13-1-3') or other=='9-1-2' and (rack or support):
                field_rack=other=='9-1-2' and rack and item['answers'].get('install_type')=='현장제작 설치'
                group=review([(i,pipe,pipe_name),(j,item,name)],PLANT_MESSAGE,pair=True,rack=field_rack)
                output.append(group)
    scaffold, nets = [], []
    for i, item, name, result in evaluated:
        if not result or result.get('division') != '공통' or not result['resources']:
            continue
        code, answers = result['code'], item['answers']
        if code=='2-8-8':
            nets.append((i,item,name))
        elif (code in ('2-7-2','2-7-3') and answers.get('protection_net') is True
              or code=='2-7-1' and answers.get('site_net')=='보호망 포함'):
            scaffold.append((i,item,name))
    if scaffold and nets:
        output.append(review(scaffold+nets, NET_MESSAGE, net_base_count=len(scaffold)))
    return output
