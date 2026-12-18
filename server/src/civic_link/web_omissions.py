"""Extract conditional submission alternatives from cited Government24 guides."""

from collections import defaultdict
import re

# Retain the original official link with only public navigation parameters.
_GUIDE = re.compile(
    r'https://(?:www|m)\.gov\.kr/mw/AA020InfoCappView\.do\?CappBizCD=([0-9]{11})'
    r'(?:&(?:HighCtgCD=[A-Z0-9]{0,9}|Mcode=[0-9]{1,6}|tp_seq=[0-9]{1,2}))*'
)
_HEADINGS = {
    '민원인이제출하지않아도되는서류(담당공무원이확인)': '담당 공무원 확인',
    '민원인이제출하지않아도되는서류(본인정보제공요구)': '본인정보 제공 요구',
}
_ENGLISH = '영문증명 신청 시'
_ROLES = {'본인이 신청하는 경우': '본인 신청', '대리인이 신청하는 경우': '대리인 신청',
          '영문증명을 신청하는 경우': _ENGLISH}

# A closed vocabulary of document names, independent of the service or question.
# Never copy arbitrary lines, form inputs or unrecognized qualifications into a hint.
_DOCUMENTS = {name.replace(' ', ''): name for name in (
    '주민등록등(초)본', '주민등록표 등·초본', '주민등록표 등본', '주민등록표 초본',
    '주민등록등본', '주민등록초본', '법인등기부등본', '법인등기사항증명서',
    '가족관계증명서(상세)', '가족관계증명서', '가족관계기록사항에 관한 증명서',
    '해외이주신고확인서', '여권', '여권정보', '국민기초생활수급자증명',
    '국가유공자(유족)/5·18민주유공자(유족) 확인서', '한부모가족증명서', '외국인등록사실증명',
)}
_NOTES = {
    '(영문표기 병적증명서 신청의 경우에만 해당)': '영문 표기 병적증명서 신청 시',
    '(주민등록을 달리하는 가족 확인 등)': '주민등록을 달리하는 가족 확인 등',
    '(해외이주일 경우) 1부': '해외이주 시 1부',
}


def _document(line):
    if line in ('(영문증명을 신청하는 경우) 여권', '영문증명을 신청하는 경우 여권'):
        return '여권', _ENGLISH
    condition = ''
    for suffix, note in _NOTES.items():
        if line.endswith(suffix):
            line, condition = line.removesuffix(suffix), note
            break
    return _DOCUMENTS.get(line.replace(' ', '').replace('5.18', '5·18')), condition


def _entries(text):
    method = role = ''
    for raw in text.splitlines():
        line = ' '.join(raw.split())
        if heading := _HEADINGS.get(line.replace(' ', '')):
            method, role = heading, ''
            continue
        if not method or not line:
            continue
        if line.startswith('※민원처리에 관한 법률') and line.endswith('확인 가능한 서류'):
            continue
        if line.startswith(('참고', 'QR코드', '부가정보', '근거법령', '민원인이 제출', '※')):
            method = ''
            continue
        label = re.sub(r'^\d+\.\s*', '', line)
        if label in _ROLES:
            role = _ROLES[label]
            continue
        if re.fullmatch(r'이해관계인의 [가-힣 ]+ 초본 발급[ㆍ·]열람', label):
            role = '이해관계인의 초본 발급·열람 시'
            continue
        # Unsupported subgroups, cross-references and section boundaries must
        # never leak a new document into the preceding applicant's scope.
        if role is None:
            continue
        # Some lists were flattened into one line. If the dash introduces
        # a caveat instead of a second document, do not strip that caveat.
        items = [_document(part) for part in line.split('- ')]
        if not all(document for document, _ in items):
            role = None
            continue
        for document, note in items:
            yield document, method, role, note


def omissions(rows):
    """Return only explicit, scoped possibilities. Never infer that a user qualifies."""
    groups = {}
    for row in rows:
        url, title, text = (row.get(k) for k in ('source', 'title', 'text'))
        if not all(isinstance(s, str) for s in (url, title, text)):
            continue
        title = title.partition(' / ')[0].strip()
        guide = _GUIDE.fullmatch(url)
        if not guide or not re.fullmatch(r'[가-힣()· ]{2,80}', title):
            continue
        for document, method, role, note in _entries(text):
            service = groups.setdefault(document, {}).setdefault(
                guide[1], {'title': title, 'url': url, 'conditions': defaultdict(set)})
            service['conditions'][method, note].add(role)

    result = []
    for document, services in groups.items():
        for service in services.values():
            conditions = []
            for (method, note), roles in service.pop('conditions').items():
                if roles == {'본인 신청', '대리인 신청'}:
                    roles = {'본인·대리인 신청'}
                for role in sorted(roles):
                    parts = dict.fromkeys(filter(None, (role, note, method)))
                    conditions.append(' · '.join(parts))
            service['condition'] = ' / '.join(conditions)
        result.append({'document': document, 'services': list(services.values())})
    return result


def omission_hint(row):
    """Compact source-local data for the existing decision, without URLs or extra calls."""
    by_condition = defaultdict(list)
    for entry in omissions([row]):
        by_condition[entry['services'][0]['condition']].append(entry['document'])
    return ' / '.join(f"{condition} → {', '.join(docs)}" for condition, docs in by_condition.items())
