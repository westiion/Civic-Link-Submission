"""Government guides and their direct statutory citations in the bundled graph."""

from collections import defaultdict
import re
from unicodedata import normalize
from urllib.parse import parse_qs, urlsplit


# Public guidance checked 2026-12-15. These are separately attributable sources,
# not new graph edges. Passport references in the original corpus concern ID
# checks and certificates of issuance, not applications for a travel document.
_MOFA = 'https://www.passport.go.kr/home/kor/contents.do?menuPos='
PASSPORT_HOSTS = frozenset({'www.passport.go.kr', 'www.gov.kr', 'www.seongnam.go.kr'})
PASSPORT_GUIDES = (
    ('passport-first', '외교부 · 18세 이상 여권 최초 발급',
     '처음 전자여권을 만드는 경우 온라인 신청은 불가하다. 국내 여권사무 대행기관이나 재외공관에 본인이 '
     '방문하는 것이 원칙이며 질병·장애 등 예외는 대리 신청 요건을 확인한다. '
     '여권발급신청서, 유효한 신분증, 최근 6개월 이내 촬영한 여권 사진 1매를 준비한다. '
     '가족관계기록사항 증명서는 행정정보 공동이용으로 확인되면 제출을 생략할 수 있다.',
     _MOFA + '3'),
    ('passport-minor', '외교부 · 18세 미만 여권 최초 발급과 대리 신청',
     '만 18세 미만의 첫 여권은 방문 신청한다. 친권자·후견인이 직접 신청해도 법정대리인 동의서가 필요하다. '
     '공동친권이면 두 사람의 정보를 모두 기재하고 대표자가 서명한다. 여권발급신청서, 6개월 이내 여권 사진 1매, '
     '방문한 대리인의 신분증을 준비한다. 동의서에 서명한 법정대리인이 직접 오면 인감증명서 등은 생략된다. '
     '그 외에는 법정대리인 인감증명서 또는 본인서명사실확인서·전자본인서명확인서가 필요하다. '
     '가족관계증명서·기본증명서 등은 행정정보로 확인되면 생략한다. 만 18세 이상 2촌 이내 친족이 '
     '대신 신청할 때는 위임장과 법정대리인 신분증(사본 가능)도 필요하다.',
     _MOFA + '4'),
    ('passport-renew', '외교부 · 여권 갱신과 유효기간 만료 전후 재발급',
     '여권을 받은 적이 있다면 유효기간이 끝났거나 만료 전 새 여권을 원하는 경우에도 재발급을 신청한다. '
     '만 18세 이상 방문 신청 시 여권발급신청서, 유효한 신분증, 최근 6개월 이내 여권 사진 1매와 '
     '유효기간이 남은 기존 여권을 지참한다. 가족관계기록사항 증명서는 행정정보로 확인되면 생략한다. '
     '만 18세 미만 방문 재발급은 신청서, 사진, 법정대리인 동의서와 가족관계 확인 서류, 유효한 기존 여권을 준비한다. '
     '법정대리인의 서명·인감 증빙은 동의서 서명자가 직접 방문하면 생략한다. '
     '여권에 기재된 정보를 정정·변경하려면 국내 여권사무 대행기관이나 재외공관에 방문 신청한다.',
     _MOFA + '7'),
    ('passport-online', '정부24 · 여권 재발급 온라인 신청',
     '전자여권 발급 이력이 있는 대한민국 국민은 국내 수령 시 정부24에서 규격에 맞는 사진 파일로 재발급을 '
     '신청할 수 있다. 최초 전자여권, 긴급·관용·외교관 여권, 로마자성명 변경, 개명이나 주민등록정보 정정 후 '
     '첫 발급, 행정제재·상습분실 등은 방문한다. 최근 5년 안에 분실신고가 있고 직전 여권의 유효기간이 '
     '남은 경우에도 온라인 신청이 안 된다. 국내 만 18세 미만은 법정대리인이 대신 신청·수령할 수 있다. '
     '공동친권자 모두의 동의가 필요하며 친권·후견인 자격을 별도로 확인해야 하면 방문한다. '
     '온라인 신청 후 지정 기관을 바꿀 수 없고 수령 시 한 번 방문한다. 유효한 기존 여권은 수령 시 반납한다. '
     '국내 통상 근무일 기준 8일이며 성수기·야간 접수 등은 더 걸릴 수 있다. '
     '유효기간이 남아 있는 여권을 잃어버렸다면 분실신고부터 해야 한다.',
     'https://www.gov.kr/portal/service/serviceInfo/126200000030'),
    ('passport-pickup', '외교부 · 온라인 여권 신청 조건과 방문 수령',
     '전자여권을 발급받은 적이 있는 국민은 국내 정부24, 국외 재외동포 365민원포털에서 본인 인증 후 '
     '재발급을 신청할 수 있다. 잔여 유효기간을 그대로 부여받거나 최근 5년 내 두 번 이상 분실했거나, '
     '5년 내 한 번 분실하고 아직 유효한 여권이 있는 경우 등은 온라인 접수가 제한된다. '
     '수령은 본인 방문이 원칙이다. 유효한 기존 여권이 있으면 그 여권을, 없으면 신분증을 지참한다. '
     '만 18세 미만 자녀의 여권을 온라인 신청한 법정대리인은 대신 받을 수 있다.',
     _MOFA + '11'),
    ('passport-fees', '외교부 · 여권 발급 수수료',
     '국내 일반 전자여권 비용은 국제교류기여금을 포함한다. 복수여권은 만 18세 이상 10년 기준 '
     '26면 49,000원, 58면 52,000원이다. 5년짜리는 만 8세 이상 18세 미만이 26면 41,000원, '
     '58면 44,000원이고 만 8세 미만이 26면 32,000원, 58면 35,000원이다. '
     '기존 여권의 잔여 유효기간만 받는 재발급은 27,000원이다. 온라인 결제 시 별도 이용료가 붙는다.',
     _MOFA + '41'),
    ('passport-lost', '정부24 · 여권 분실 신고',
     '여권을 잃어버리면 여권사무 대행기관에 방문하거나 정부24 또는 재외동포 365민원포털에서 분실을 신고한다. '
     '신고 즉시 여권이 무효가 되며 취소할 수 없고 나중에 찾아도 다시 쓸 수 없다. '
     '만 18세 미만의 방문 신고에는 법정대리인 동의서가 필요하다. 분실 횟수에 따라 재발급 여권의 유효기간이 제한될 수 있다.',
     'https://www.gov.kr/portal/service/serviceInfo/126200000028'),
    ('passport-replace', '외교부 · 여권 분실·훼손 시 재발급',
     '분실 시 여권분실신고서, 훼손 시 손상된 여권을 준비한다. '
     '공통 서류는 여권발급신청서, 신분증, 여권 사진 1매와 가족관계기록에 관한 증명서다. '
     '방문 접수처는 국내 여권사무 대행기관과 재외공관이다. 온라인 재발급은 분실 횟수와 유효기간에 따라 '
     '제한되므로 분실 신고와 별도로 신청 자격을 확인한다.',
     _MOFA + '9'),
    ('passport-abroad', '외교부 · 해외여행 중 여권 분실과 습득',
     '해외여행 중 여권을 잃어버렸다면 가까운 우리 재외공관을 찾아 분실 신고와 새 여권 발급을 진행한다. '
     '현지 경찰에 신고한 경우에도 재외공관에 알린다. 다른 사람의 여권을 주웠다면 국내 여권사무 대행기관이나 '
     '공공기관 유실물센터에 맡길 수 있다.',
     _MOFA + '26'),
    ('passport-photo', '외교부 · 여권 사진 규격',
     '신청 전 6개월 안에 모자를 벗고 정면에서 찍은 천연색 상반신 사진을 사용한다. 배경은 테두리 없는 '
     '균일한 흰색이고 가로 3.5cm, 세로 4.5cm에 정수리부터 턱까지 3.2~3.6cm여야 한다. '
     '사진을 편집해 배경을 지우거나 합성할 수 없다.',
     _MOFA + '32'),
    ('passport-upload', '외교부 · 온라인 여권 사진 파일',
     '최근 6개월 이내 사진을 JPG 또는 JPEG로 준비한다. 최대 500KB, 가로 413픽셀·세로 531픽셀을 '
     '권장한다. 업로드 가능한 범위는 가로 395~431픽셀, 세로 507~550픽셀이다.',
     _MOFA + '12'),
    ('passport-delivery', '정부24 · 여권 신청과 수령 방법',
     '처음 신청할 때는 시군구청 등 여권 접수기관을 방문한다. 방문 신청은 지정 기관 수령 또는 유료 '
     '개별 우편 배송 서비스를 이용할 수 있다. 온라인 신청은 반드시 방문 수령해야 한다. '
     '정부24의 일반여권 처리기간 안내는 총 8일이며 토요일과 공휴일을 제외한다.',
     'https://www.gov.kr/mw/AA020InfoCappView.do?CappBizCD=12600000001'),
    ('passport-office', '성남시청 · 여권 신청 접수 안내',
     '성남시의 여권 접수처는 중원구 성남대로 997 성남시청 1층 종합민원실이다. 평일 주간은 오전 9시부터 '
     '오후 6시까지며 공휴일과 대체공휴일은 쉰다. 대기자가 많으면 조기 마감할 수 있다. '
     '방문 전 성남시 안내에서 야간 접수 운영과 휴무를 확인한다.',
     'https://www.seongnam.go.kr/cn02040801'),
    ('passport-locator', '외교부 · 국내 여권 접수처와 수령 기관 찾기',
     '외교부 국내 대행기관 목록에서 지역별 접수처와 주소를 찾을 수 있다. 야간 민원실 운영, 긴급여권 발급, '
     '온라인 신청 여권 수령 가능 여부로 검색할 수 있다. 주소와 운영 시간이 바뀔 수 있어 방문 전 해당 기관에 확인한다.',
     'https://www.passport.go.kr/home/kor/substitutional/index.do?menuPos=28'),
    ('passport-mail', '외교부 · 여권 개별 우편배송 신청',
     '수령을 위해 다시 방문하기 어렵다면 창구에서 여권을 신청할 때 개별 우편배송도 함께 신청할 수 있다. '
     '배송료는 카드로 5,500원을 낸다. 지정된 수령인이 신분증을 제시하고 직접 받는다. '
     '온라인 재발급이나 48시간 내 발급 전자여권에는 이 서비스를 이용할 수 없다.',
     _MOFA + '45'),
    ('passport-proxy', '외교부 · 여권 대리 신청 자격과 증빙',
     '일반여권은 본인이 신청한다. 만 18세 미만은 법정대리인이나 만 18세 이상 2촌 이내 친족도 신청할 수 있다. '
     '성인은 질병·장애·사고로 직접 신청할 수 없어 외교부가 특별히 인정하는 경우에 대리 신청이 가능하다. '
     '방문 전 대리인 자격을 확인한다. 위임장, 위임자 신분증(사본 가능), 대리인 신분증, 가족·친족관계 증빙, '
     '직접 방문이 불가능한 사유를 명시한 전문의의 진단서나 소견서가 필요하다. 장애인등록증만으로는 부족하다.',
     _MOFA + '2'),
)


def passport_guides(query: str) -> list[str]:
    """Select up to four complementary sources, retaining each operative exception."""
    text = re.sub(r'[\W_]+', '', normalize('NFKC', query))
    if '여권' not in text or re.search(
        r'여권(?:정보증명|발급기록|발급신청서류증명|실효확인|사본증명|사실증명)|'
        r'여권(?:을|도)?(?:신분증으로|신분증대신|신분증대용)|신분증(?:으로|대신|대용으로)여권|'
        r'여권(?:으로|만으로|으로도)(?:신분|본인|인증|대체)|'
        r'여권(?:신장|정당|후보|야권)', text
    ):
        return []
    if (re.search(r'등본|초본|증명서|주민등록증|면허증|인감', text)
            and not re.search(r'여권(?:을|이|은)?(?:신청|발급|갱신|재발급|분실|만들|만료|사진|수령)', text)
            and re.search(r'여권(?:으로|도되|도가능|만있|가져|지참|내도|보여|제시|가능|되나요|돼)', text)):
        return []
    if text == '여권':
        return ['passport-first', 'passport-renew', 'passport-minor', 'passport-lost']

    first = re.search(r'최초|처음|첫(?:여권|발급|신청)|신규|발급받은적(?:이)?없', text)
    renew = re.search(r'갱신|재발급|다시|만료|연장|기한|유효기간|기존여권|바꾸|변경|정정', text)
    minor = re.search(r'미성년|자녀|아이|아기|아동|청소년|초등|중학생|고등학생|친권|법정대리|아들|우리딸|18세미만|'
                      r'(?<!\d)(?:[0-9]|1[0-7])(?:살|세)(?!이상)', text)
    lost = re.search(r'분실|잃어|잃었|도난|잃은|없어졌', text)
    damaged = re.search(r'훼손|손상|찢어|젖었|물에빠', text)
    online = re.search(r'온라인|인터넷|비대면|정부24|집에서|모바일|방문없이|전자신청', text)
    fee = re.search(r'수수료|비용|얼마(?!나)|얼마나(?:들|드)|가격|요금|금액|돈|무료|유료|몇원|26면|58면', text)
    if fee and re.search(r'사진|픽셀|해상도', text) and not re.search(r'수수료|비용|가격|요금|얼마나드', text):
        fee = None
    overview = re.search(r'전반|전체과정|처음부터끝까지|총정리|모든것', text)
    paperwork = re.search(r'준비|구비|서류|챙겨|지참|신분증|필요한것|뭐필요', text)
    office = re.search(r'어디|접수처|발급처|가까운|수령기관|주민센터|구청|시청|야간|주말|운영시간|성남', text)
    photo = re.search(r'사진|픽셀|해상도', text)
    mail = re.search(r'등기|우편|배송|택배|재방문|두번방문|한번만방문', text)
    pickup = re.search(r'수령|받으러|찾으러|방문횟수', text)
    duration = re.search(r'발급기간|처리기간|며칠|몇일|얼마나걸|소요|언제나와|언제쯤', text)
    proxy = re.search(r'대리|대신|위임|거동|장애|질병', text)

    # Fees cover both adult and child bands. Do not add a full application
    # checklist just because the question mentions an age or renewal.
    if fee and not any((paperwork, office, photo, mail, pickup, duration, overview,
                        re.search(r'절차|방법|가능|자격|어떻게신청', text))):
        return ['passport-fees']
    if re.search(r'습득|주웠', text) and not lost:
        return ['passport-abroad']

    picks = []
    if (fee and not mail) or overview:
        picks.append('fees')
    if lost or damaged:
        if lost:
            if re.search(r'해외|외국|국외|여행중', text):
                picks.append('abroad')
            picks.append('lost')
        if damaged or renew or paperwork or not re.search(r'신고|효력|취소|찾았', text):
            picks.append('replace')
        if minor and (renew or paperwork):
            picks.append('minor')
        if online and (renew or damaged or '신고' not in text):
            picks.extend(['online', 'pickup'])
    elif photo and not paperwork:
        picks.extend(['upload', 'photo'] if online or '파일' in text else ['photo'])
    elif mail:
        picks.append('mail')
        if online:
            picks.append('pickup')
        elif first:
            picks.append('minor' if minor else 'first')
    elif pickup:
        picks.extend(['pickup', 'online'] if online else ['delivery', 'pickup'])
    elif duration and not paperwork:
        picks.append('online' if online else 'delivery')
    elif online and (not first or renew):
        picks.extend(['online', 'pickup'])
        if minor and (paperwork or proxy):
            picks.append('minor')
    elif minor:
        picks.append('minor')
        if renew:
            picks.extend(['renew', 'online'])
    elif proxy:
        picks.append('proxy')
        if paperwork:
            picks.append('renew' if renew else 'first')
    elif renew:
        picks.append('renew')
        if not paperwork:
            picks.append('online')
    elif first:
        picks.append('first')
        if not (online or paperwork or office):
            picks.extend(['locator', 'mail'])
    elif not office or paperwork or overview:
        picks.extend(['first', 'renew'])
        if not paperwork:
            picks.append('online')
    if office:
        picks.append('office' if '성남' in text else 'locator')
    if photo and paperwork:
        picks.append('upload' if online else 'photo')
    return ['passport-' + key for key in picks[:4]]


def _guide_id(url: str) -> str | None:
    # Desktop and mobile links have the same ID but different navigation parameters.
    parts = urlsplit(url)
    if (parts.scheme != 'https' or parts.netloc not in ('www.gov.kr', 'm.gov.kr')
            or parts.path != '/mw/AA020InfoCappView.do'):
        return None
    ids = parse_qs(parts.query, keep_blank_values=True).get('CappBizCD', [])
    return ids[0] if len(ids) == 1 and ids[0].isdigit() else None


def law_index(graph, evidence):
    """Use the validated in-memory graph, without parsing the large sidecar a second time."""
    if graph.graph['corpus_fingerprint'] != evidence['corpus_fingerprint']:
        return {}
    nodes = graph.nodes
    parents = {a: nodes[b] for a, b, edge in graph.edges(data=True)
               if edge['relation'] == 'PART_OF'}
    records = evidence['records']
    index = defaultdict(list)
    for src, dest, edge_id, edge in graph.edges(keys=True, data=True):
        if edge['relation'] != 'GROUNDED_BY':
            continue
        service, article = nodes[src], nodes[dest]
        law = parents.get(dest)
        if (not law or law['type'] != 'Law' or article['type'] != 'Article'
                or service['type'] != 'Service'
                or article['source_document_id'] != law['source_document_id']):
            continue
        title = f"{law['label']} {article['label']}"
        article_records = evidence['node_bindings'].get(dest, [])
        url = next((records[key]['source_url'] for key in article_records
                    if records[key]['source_document_id'] == law['source_document_id']
                    and records[key]['source_url'].startswith('https://www.law.go.kr/LSW/')), None)
        if not url:
            continue
        for key in evidence['edge_bindings'].get(edge_id, []):
            record = records[key]
            if record['source_document_id'] != service['entry_source_document_id']:
                continue
            guide = _guide_id(record['source_url'])
            if guide and (title, url) not in index[guide]:
                index[guide].append((title, url))
    # Prefer issuance/inspection provisions over incidental citations to the same statute.
    for links in index.values():
        links.sort(key=lambda item: not any(term in item[0] for term in ('발급', '교부', '열람')))
    return dict(index)


def related_laws(sources: list[dict], citations: dict) -> list[dict]:
    """Return up to three distinct law links. Missing optional data must not block chat."""
    results = []
    try:
        seen = {source['url'] for source in sources}
        for source in sources:
            guide = _guide_id(source['url'])
            if not guide:
                continue
            for title, url in citations.get(guide, []):
                if url not in seen:
                    seen.add(url)
                    results.append({'title': title, 'url': url})
                    if len(results) == 3:
                        return results
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return results
