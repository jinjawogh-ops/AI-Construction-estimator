"""Shared field vocabulary for routing, candidate retrieval and scope validation."""
import re
from unicodedata import normalize


REMOVE = ('취외', '탈거', '떼어냄', '떼어내기', '떼어내는', '해체', '철거')
INSTALL = ('재취부', '재설치', '취부', '설치', '신설')
AMBIGUOUS = ('탈착', '교체', '이설')
RESTORE = ('원복', '복구')
SCOPE_OPTIONS = [
    '신규 설치만', '기존 기기 철거만', '이미 분리한 기존 기기 재설치만',
    '기존 기기 취외 후 재취부', '기존품 철거 후 신규품 교체',
    '이미 분리된 기존품의 폐기와 신규 설치 · 철거 없음', '아직 확인하지 못함',
]
SCOPE_LABEL = '실제 작업 범위를 선택하세요.'
SCOPE_REQUIRED = '설치·철거·재사용의 실제 작업 범위를 확인해야 공량을 확정할 수 있습니다.'
SCOPE_CONFLICT = '작업명과 선택한 작업 범위가 다릅니다. 작업명과 현장 조건을 다시 확인하세요.'
_NEGATED_ACTION = re.compile(r'(?:미(?:설치|시공|취부|해체|철거|부착|장착)|'
                             r'(?:설치|시공|취부|해체|철거|부착|장착|제거|분리)(?:제외|없이|하지않\w*|안함))')
_SURFACE_CLEANING = re.compile(r'(?:기존도막|도막|녹|스케일|이물질|먼지|오염물)(?:을|를)?제거')
_REMOVAL = (r'제거(?!제|작업용|율)', r'분리(?!형|식|막|대|기|작업용)', r'떼(?:어내|어낸|고|기|낸|다)')
_INSTALLATION = (r'재시공', r'(?:신규|신관)시공', r'신규(?:보온|배관)', r'재조립', r'부착', r'장착',
                 r'다시(?:달(?:기|고|다|아|았)|다는)')
_DISCARD = re.compile(r'폐기(?:처리)?(?:한?후|하고|및|뒤)')


def discard_install(name):
    return (_DISCARD.search(name) and has_action(name,INSTALL + _INSTALLATION)
            and not has_action(name,('재취부','재설치','재조립'))
            and not has_action(name,REMOVE + _REMOVAL))
_EQUIPMENT = re.compile(r'밸브|valve|펌프|pump|기기|익스팬션|익스펜션|신축이음|배관|파이프|pipe|강관|동관|보온|단열')
FACILITY = ('그레이팅', '정비편의시설', '정비용발판', '작업발판', '철골프레임',
            '철제지지대', '점검용플랫폼', '점검용난간', '정비용난간', '점검계단', '철골제작')
SPLIT_MESSAGE = ('작업 범위를 확정하세요. 기존품 취외와 기존품 재취부 또는 신규품 설치를 '
                 '각각의 품으로 나누고, 단계별 물량과 원문을 확인하세요.')
FACILITY_MESSAGE = '정비편의시설에는 교량·철도 교상발판 품을 적용할 수 없습니다. 설치 방식과 해당 원문 단위를 확인하세요.'


def compact(name):
    return re.sub(r'\s+', '', normalize('NFKC', name)).casefold()


def has_action(name, words):
    return any(re.search(r'(?:' + word + r')(?!용|제외|없이|않|하지않)', name) for word in words)


def classify(name, answer=None):
    name = _SURFACE_CLEANING.sub('', _NEGATED_ACTION.sub('', compact(name)))
    install = has_action(name, INSTALL + _INSTALLATION)
    remove = has_action(name, REMOVE + _REMOVAL)
    restore = has_action(name, RESTORE)
    if discard_install(name):
        return confirmed_phase(name,answer) or 'ambiguous'
    if has_action(name, AMBIGUOUS) or restore and not (install or remove):
        return confirmed_phase(name, answer) or 'ambiguous'
    if remove and restore:
        install = True
    if not (install or remove) and requires_scope(name):
        return confirmed_phase(name, answer)
    return 'both' if install and remove else 'install' if install else 'remove' if remove else None


def requires_scope(name):
    name = _SURFACE_CLEANING.sub('', _NEGATED_ACTION.sub('', compact(name)))
    if has_action(name, AMBIGUOUS):
        return True
    if discard_install(name):
        return True
    if has_action(name, INSTALL + _INSTALLATION + REMOVE + _REMOVAL):
        return False
    return has_action(name, RESTORE) or bool(_EQUIPMENT.search(name)
           and not any(word in name for word in ('도장','녹막이','방청','바탕','보호망','지지대','가대','행거','조립말비계')))


def confirmed_phase(name, answer):
    name = _SURFACE_CLEANING.sub('', _NEGATED_ACTION.sub('',compact(name)))
    if discard_install(name):
        return 'install' if answer==SCOPE_OPTIONS[5] else None
    if has_action(name,('교체','이설')) or has_action(name, RESTORE) and answer != SCOPE_OPTIONS[2]:
        return None
    if ('밸브' in name or 'valve' in name) and has_action(name,('탈착',)):
        if has_action(name,INSTALL + _INSTALLATION) and answer not in SCOPE_OPTIONS[:1]+SCOPE_OPTIONS[2:3]:
            return None
        if has_action(name,REMOVE + _REMOVAL) and answer != SCOPE_OPTIONS[1]:
            return None
    elif has_action(name, AMBIGUOUS):
        return None
    if answer in (SCOPE_OPTIONS[0], SCOPE_OPTIONS[2]):
        return 'install'
    if answer == SCOPE_OPTIONS[1]:
        return 'remove'
    return None


def scope_issue(name, answer, integrated=False):
    if not requires_scope(name):
        if needs_split(name, integrated):
            return SPLIT_MESSAGE
        if answer is not None:
            phase = classify(name)
            text = compact(name)
            if ((phase == 'install' and answer not in (SCOPE_OPTIONS[0], SCOPE_OPTIONS[2]))
                    or (phase == 'remove' and answer != SCOPE_OPTIONS[1])
                    or (phase == 'install' and '신규' in text and answer == SCOPE_OPTIONS[2])
                    or (phase == 'install' and has_action(text,('재취부','재설치')) and answer == SCOPE_OPTIONS[0])):
                return SCOPE_CONFLICT
        return None
    if has_action(compact(name),RESTORE) and answer == SCOPE_OPTIONS[4]:
        return SCOPE_CONFLICT
    if answer in SCOPE_OPTIONS[3:5]:
        return SPLIT_MESSAGE
    if answer is None or answer == SCOPE_OPTIONS[-1]:
        return SCOPE_REQUIRED
    if _NEGATED_ACTION.search(compact(name)) or not confirmed_phase(name, answer):
        return SCOPE_CONFLICT
    return None


def needs_split(name, scaffold_pair=False):
    intent = classify(name)
    return intent == 'ambiguous' or intent == 'both' and not scaffold_pair


def valve_intent_pending(item):
    group=item.get('valve_group')
    if not isinstance(group,dict) or group.get('mode')!='replace' or item.get('valve_intent_confirmed')=='replace':
        return False
    if item.get('valve_intent_unconfirmed') is True:
        return True
    title=compact(group.get('title') or '')
    return '신규' not in title and '신설' not in title and has_action(title,REMOVE) and has_action(title,INSTALL)


def is_facility(name):
    name = compact(name)
    return any(word in name for word in FACILITY)


def pipe_insulation_target(name, *, allow_generic=False):
    n = compact(name)
    if not any(word in n for word in ('보온','단열')):
        return False
    if any(word in n for word in ('밸브','valve','엘보','플랜지','행거','부속','fitting','hanger',
                                  '덕트','베셀','용기','탱크','펌프','비계','도장','방청','기기','보냉','벽체','천장')):
        return False
    return allow_generic or any(word in n for word in ('배관','파이프','pipe','직관'))


def removal_candidate(name, scope_answer=None):
    if classify(name, scope_answer) not in ('remove','both','ambiguous'):
        return None
    name = compact(name)
    if '보온' in name or '단열' in name:
        return '4-1-4'
    if any(x in name for x in ('밸브', 'valve', '펌프', 'pump', '익스팬션', '신축이음')):
        return '4-1-7'
    if '배관' in name or any(x in name for x in ('파이프', '강관', '동관', 'pvc')):
        return '4-1-7' if 'pvc' in name or '염화비닐' in name else '4-1-1'
    return None


def states_reuse(name):
    n = re.sub(r'(?:미|비)재사용|재사용(?:하지않|안함|안하고|아님|없음|불가|없이|금지)', '', compact(name))
    return '재사용' in n
