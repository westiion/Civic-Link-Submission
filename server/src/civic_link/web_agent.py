"""A compact presentation adapter for the original interactive retrieval agent."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from secrets import token_urlsafe
from threading import Event
from urllib.parse import urlsplit

from .agent import AgentConfig, InteractiveAgent
from .agent.client import ModelError
from .agent.protocol import CHECK_STATUSES, _unique_object, parse_decision
from .agent.session import SessionError
from .web_graph import PASSPORT_GUIDES, PASSPORT_HOSTS, passport_guides, related_laws
from .web_retrieval import _WebGraph
from .web_llm import RelayBlockedError, RelayFormatError, mask_input
from . import web_policy as policy
from .web_prompts import messages as build_messages
from .web_omissions import omission_hint, omissions

# Individually attributable guides supplement the SQLite snapshot.
# Exact guide lookups can skip the corpus. Other topics use the search and graph tools.
_GUIDES = (
    ('climate', '기후행동 실천포털 · 탄소중립이란?',
     '온실가스 배출을 줄이고 남은 배출량은 흡수·제거해 순배출량을 0으로 만드는 것이 탄소중립이다. '
     '교통수단 이용, 제품 소비와 폐기 과정에서도 온실가스가 발생한다.',
     'https://gihoo.or.kr/menu.es?mid=a11301000000'),
    ('wallet', '행정안전부 · 종이 대신 전자증명서',
     '정부 전자문서지갑으로 지원되는 전자증명서를 모바일에서 발급·열람·제출할 수 있다. '
     '해당 증명서와 받는 기관에서 전자 제출을 지원하는지 확인해야 한다. '
     '방문이 필요하지 않은 민원은 집에서 인터넷으로 신청할 수 있다. '
     '종이로 출력하는 대신 전자증명서를 바로 보내면 제출을 위한 이동과 종이 사용을 줄일 수 있다.',
     'https://www.mois.go.kr/frt/bbs/type002/commonSelectBoardArticle.do?bbsId=BBSMSTR_000000000205&nttId=128612'),
    ('family', '법원 · 전자가족관계등록시스템',
     '법원 전자가족관계등록시스템의 증명서 발급 메뉴에서 가족관계증명서, 기본증명서, 혼인관계증명서 등을 신청할 수 있다.',
     'https://efamily.scourt.go.kr/index.jsp'),
    ('family-fee', '법원 · 가족관계증명서 온라인 발급 자격과 수수료',
     '가족관계증명서의 온라인 발급은 무료다. 본인, 부모, 배우자 또는 자녀가 신청할 수 있다.',
     'https://efamily.scourt.go.kr/sm/ovs/SmTopEnglishInformation.do?guideCd=0000010003&guideYn=Y'),
    ('paperless', '정부 전자문서지갑 · 전자증명서 발급 안내',
     '주민등록표 등본·초본과 가족관계증명서는 전자증명서 발급 대상이다. 휴대폰에서 정부24 등 지원 앱으로 '
     '전자증명서를 발급받아 전자문서지갑에 보관하고 제출할 수 있다.',
     'https://www.dpaper.kr/ewp/smm/elcrtInfo.do'),
    ('recipient', '정부 전자문서지갑 · 전자증명서 보내기',
     '회사에 종이 서류를 내기 어렵거나 프린터가 없다면 담당자에게 해당 증명서를 전자문서로 받는지 먼저 확인한다. '
     '정부 전자문서지갑의 보내기에서 등록된 제출처를 검색하거나 전자문서지갑이 있는 법인·개인에게 보낼 수 있다. '
     '지갑이 없는 담당자에게는 일시적인 열람만 제공하는 방법도 있다. 열람만으로 정식 제출이 인정된다고 단정할 수 없다.',
     'https://www.dpaper.kr/bbs/faq/BbsFaqList.do?pageIndex=7'),
    ('university', '대학(교) 졸업(예정)증명서 발급',
     '대학 졸업 또는 졸업예정 증명은 정부24에서 인터넷으로 신청하거나 방문·팩스·민원우편으로 신청할 수 있다. '
     '온라인은 본인만 신청할 수 있다. 기관을 방문하지 않고 직접 발급·출력하려면 소속 대학교 홈페이지 안내를 확인하거나 학교에 문의한다.',
     'https://www.gov.kr/mw/AA020InfoCappView.do?CappBizCD=13404000009'),
    ('transcript', '대학교 성적 증명',
     '대학 성적 증명은 정부24에서 인터넷으로 신청하거나 방문·팩스·민원우편으로 신청할 수 있다. '
     '온라인은 본인만 신청할 수 있다. 기관을 방문하지 않고 직접 발급·출력하려면 소속 대학교 홈페이지 안내를 확인하거나 학교에 문의한다.',
     'https://www.gov.kr/mw/AA020InfoCappView.do?CappBizCD=13404000008'),
    ('campus-bundle', '정부24 · 대학 제증명 일괄 신청',
     '같은 대학의 졸업증명서와 성적증명서 등 필요한 증명서를 정부24에서 한 번에 신청할 수 있다. '
     '온라인 신청은 본인만 가능하며, 신청 후에는 가까운 행정기관 등에서 방문 수령한다. '
     '신분증을 준비하고 수령 기관과 수수료를 확인한다.',
     'https://www.gov.kr/mw/AA020InfoCappView.do?CappBizCD=SG4CADM3001'),
    ('employment', '고용노동부 · 표준 근로계약서',
     '근로계약서 양식은 고용노동부의 개정 표준 근로계약서 및 표준 취업규칙 게시물에 있다. '
     '첨부파일에서 개정 표준근로계약서(2025년, 배포).hwp를 내려받을 수 있다. 표준 취업규칙은 별도 파일이다.',
     'https://www.moel.go.kr/local/ulsandongbu/info/policydata/view.do?bbs_seq=20250300356'),
    ('employment-terms', '고용노동부 · 근로조건 서면 명시와 교부',
     '근로계약을 체결할 때 근무 장소와 업무 등 근로조건을 명시한다. 사용자는 임금의 구성 항목·계산 방법·'
     '지급 방법, 소정근로시간, 휴일과 연차 유급휴가에 관한 사항을 서면에 명시해 근로자에게 교부해야 한다.',
     'https://1350.moel.go.kr/home/hp/data/faqView.do?faq_idx=1000000816'),
    ('lease', '법무부 · 주택임대차 표준계약서',
     '전세나 월세 주택의 계약서 양식은 법무부 주택임대차 표준계약서 게시물에서 받을 수 있다. '
     '작성할 때는 첨부파일 중 사용용 한글 파일(.hwp)을 선택한다. 원본게시용 PDF도 있다.',
     'https://www.moj.go.kr/bbs/moj/118/575868/artclView.do'),
    ('shop', '법무부 · 상가건물 임대차 표준계약서',
     '상가를 임차하는 경우 법무부의 사용용 상가건물임대차표준계약서 게시물에 첨부된 한글 파일(.hwp)을 내려받을 수 있다.',
     'https://www.moj.go.kr/bbs/moj/119/606470/artclView.do'),
    ('moving-in', '정부24 · 전입신고',
     '실제로 새 거주지에 전입한 날부터 14일 안에 새 주소지 관할 읍·면·동에 전입신고한다. '
     '정부24 인터넷 신청 또는 방문이 가능하며 수수료는 없다. 온라인 대리 신청은 불가능하다. '
     '재외국민은 읍·면·동을 방문한다. 방문할 때는 신고자와 전입하는 사람들의 신분증을 지참한다. '
     '배우자나 직계혈족인 경우에는 신고자 본인의 신분증만 지참한다.',
     'https://www.gov.kr/mw/AA020InfoCappView.do?CappBizCD=13100000016'),
    ('lease-date', '대법원 · 주택 임대차 확정일자 신청 방법',
     '주택 임대차계약에 확정일자를 받으려면 방문 시 임대차계약서 원본과 신분증을 제시한다. '
     '온라인 신청은 대법원 인터넷등기소에서 신청정보를 입력하고 임대차계약서를 전자파일로 첨부한다.',
     'https://www.law.go.kr/LSW/admRulInfoP.do?admRulSeq=2200000104061'),
    ('lease-office', '주택임대차보호법 · 확정일자 부여기관',
     '주택 임대차의 경우 해당 주택 소재지의 읍·면사무소 또는 동 주민센터, 지방법원과 그 지원, 등기소 등에서 '
     '확정일자를 받을 수 있다.',
     'https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1031734331'),
    ('lease-online', '대법원규칙 · 전자확정일자와 수수료',
     '해당 주택의 임대인이나 임차인은 대법원 인터넷등기소에서 전자확정일자를 신청할 수 있다. '
     '개인은 지정된 실명확인 인증서가 필요하다. 온라인 부여 신청 수수료는 500원이다. '
     '법원·등기소 방문 부여 수수료는 한 건 600원이며 계약서가 4장을 넘으면 초과 4장마다 100원이 추가된다. '
     '평일 16시 이후 접수된 온라인 신청은 다음 근무일에 부여될 수 있다.',
     'https://www.law.go.kr/LSW/lsInfoR.do?ancYnChk=0&chrClsCd=010202&efYd=20210610&lsiSeq=232367'),
    ('lease-report', '부동산거래신고법 · 주택 임대차 신고와 확정일자',
     '주택 임대차 계약 신고 또는 변경 신고 때 임대차계약서를 제출하고 신고 접수가 완료되면 확정일자를 '
     '부여한 것으로 본다. 전입신고를 했다는 사실만으로 이 조건을 갖췄다고 판단할 수 없다.',
     'https://law.go.kr/lsLawLinkInfo.do?chrClsCd=010202&lsJoLnkSeq=1015159531'),
    *PASSPORT_GUIDES,
)
_PASSPORT_IDS = {row[0] for row in PASSPORT_GUIDES}
_PASSPORT_TITLES = {row[1] for row in PASSPORT_GUIDES}
_SUBMISSION = ('recipient', 'paperless', 'wallet')
_LEASE_DATE = ('lease-date', 'lease-office', 'lease-online', 'lease-report')
_SUPPLEMENT = {key: dict(id=key, title=title, text=text, source=url) for key, title, text, url in _GUIDES}
_HOSTS = {'gihoo.or.kr', 'www.mois.go.kr', 'efamily.scourt.go.kr', 'www.dpaper.kr', 'www.moj.go.kr', 'www.moel.go.kr', '1350.moel.go.kr',
          'www.gov.kr', 'm.gov.kr', 'www.law.go.kr', 'law.go.kr', 'www.seongnam.go.kr', *PASSPORT_HOSTS}
# Tune only against this cross-encoder. This is a logit, not a probability.
_RELEVANCE_FLOOR = -4.5


class SearchUnavailable(Exception):
    pass


class Cancelled(Exception):
    pass


def _json(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'))


def _catalog_titles(retrieval, text, covered, *, context=''):
    """Expose only matching public titles, never a ready-made response or a button list."""
    replacement = re.split(r'말고|아니라', text)[-1]
    hint = policy.compact(replacement if policy.subject(replacement) else text + ' ' + context)
    moving = policy.moving(hint)
    if keys := passport_guides(hint):
        if covered:
            keys = [row[0] for row in PASSPORT_GUIDES]
        titles = [_SUPPLEMENT[k]['title'] for k in keys]
        return [title for title in titles if not policy.already_covered(title, covered)][:10]
    if covered and policy.alternatives(text) and not policy.subject(replacement):
        hint += policy.topic_key(covered[-1])
    titles = [row['title'] for k, row in _SUPPLEMENT.items()
              if k not in _PASSPORT_IDS and k not in ('campus-bundle', 'employment-terms')]
    # The service table has 40 labels. No vector index, graph or weights are needed here.
    db = getattr(retrieval, 'db_path', None)
    if isinstance(db, Path) and db.is_file():
        try:
            with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
                titles.extend(name for name, in conn.execute('select name from services order by service_id'))
        except sqlite3.Error:
            pass
    exact, candidates = [], []
    for title in titles:
        key = policy.topic_key(title)
        if not key or len(title) > 100 or policy.already_covered(title, covered):
            continue
        if key in hint or moving and ('전입신고' in key or '확정일자신청' in key):
            exact.append(title)
        elif key[-3:] in hint or key.endswith(('등본', '초본', '대장')) and key[-2:] in hint:
            candidates.append(title)
    return list(dict.fromkeys([*exact, *candidates]))[:10]


def _decision_schema(actions, sources, nodes, *, civic=True):
    def obj(**props):
        return {'type': 'object', 'properties': props, 'required': list(props), 'additionalProperties': False}

    def choice(items):
        return {'type': 'string', 'enum': list(items)}

    string = {'type': 'string'}
    citations = {'type': 'array', 'items': choice(sources)} if sources else {
        'type': 'array', 'items': string, 'maxItems': 0,
    }
    args = [obj(text=string, evidence_ids=citations)]
    if 'search' in actions:
        args.append(obj(query=string))
    if 'ask_user' in actions:
        args.extend([obj(question=string), obj(question=string, options={
            'type': 'array', 'items': string, 'minItems': 2, 'maxItems': 4,
        })])
        args.append(obj(text=string, evidence_ids=citations, options={
            'type': 'array', 'items': string, 'minItems': 1, 'maxItems': 4,
        }))
    if 'graph' in actions and nodes:
        target = {'target_type': choice(['node']), 'target_id': choice(nodes)}
        args.extend([obj(mode=choice(['traverse']), **target,
                         relation=choice(['GROUNDED_BY', 'REQUIRES', 'HANDLED_BY', 'PART_OF', 'REFERENCES'])),
                     obj(mode=choice(['direct']), **target)])
    check = obj(item=string, status=choice(CHECK_STATUSES), evidence_ids=citations)
    return obj(checks={'type': 'array', 'items': check, 'maxItems': 4 if civic else 0},
               action=choice(actions), arguments={'anyOf': args}, reason=string)


def _search_text(value):
    """Reserve space for passages even for a long pasted question."""
    return value if len(value) <= 300 else value[:165] + ' ' + value[-134:]


def _plain(text):
    """Keep paragraphs and lists readable in the plain-text, selectable response."""
    text = re.sub(r'(?m)^[ \t]{0,3}#{1,6}[ \t]+', '', text)
    text = re.sub(r'(?m)^[ \t]*[*-][ \t]+', '• ', text)
    text = re.sub(r'(\*\*|__|~~|`)([^\n]+?)\1', r'\2', text)
    return re.sub(r'[ \t]+\n', '\n', text).strip()


def _official_fields(item):
    """Keep the published qualification, exceptions and fee together with their source."""
    if urlsplit(item['source']).netloc not in ('www.gov.kr', 'm.gov.kr'):
        return {}
    overview = item['text'].partition('\n기본정보')[0]
    if not overview.startswith('서비스 개요\n'):
        return {}
    return dict(re.findall(r'^(신청자격|신청방법|수수료|처리기간)\n([^\n]+)', overview, re.M))


def _excerpt(row, question, *, full=False):
    """Keep exact passages and exceptions. Avoid sending unrelated sections of long portal guides."""
    body = row['text']
    if full or not _official_fields(row) or len(body) < 800:
        return body
    overview, _, detail = body.partition('\n기본정보')
    detail = detail.partition('\n부가정보')[0]
    summary, _, documents = detail.partition('\n제출 서류\n')
    key = policy.compact(question)
    if re.search(r'법적|근거|조문|제\d+조|규칙|법령|주의사항|예외', key):
        return body
    parts = [overview, summary]
    online = re.search(r'온라인|인터넷|집에서|전자증명서|프린터|수수료|비용|얼마', key)
    needs_docs = re.search(r'준비|필요한서류|구비|위임|신분증|지참|챙겨|대신|대리|제출서류|관련서류', key)
    if online and not needs_docs:
        # Preserve the entire fee section and exceptions, not just the first number.
        if hint := omission_hint(row):
            parts.append('공동이용 동의 및 조회 가능 시 직접 제출 생략 가능\n' + hint)
        return '\n'.join(parts)
    if documents:
        parts.append('제출 서류\n' + documents)
    return '\n'.join(parts)


def _topic_stage(text, selected):
    if not selected:
        return 'clarify'
    key = policy.compact(text)
    if policy.paperless(text):
        return 'submit'
    if '탄소' in key:
        return 'carbon'
    if '여권' in key and re.search(r'사진|픽셀|해상도', key):
        return 'photo'
    if re.search(r'수수료|비용|요금|얼마(?!나걸)', key):
        return 'fees'
    if re.search(r'필요한서류|위임|구비|준비물|신분증|챙겨|뭘준비', key):
        return 'paperwork'
    if '계약서' in key:
        return 'form'
    if re.search(r'온라인|인터넷|집에서', key):
        return 'online'
    return 'compare' if len(selected) > 1 else 'answer'


def _submission_groups(text, question):
    """Surface the guide's own applicant headings when one is mentioned in the question."""
    body = text.partition('\n제출 서류\n')[2].partition('민원인이 제출하지 않아도 되는')[0]
    parts = re.split(r'(?:^|\n)\d+\.\s*([^\n]+?신청하는 경우)\s*\n', body.partition('\n부가정보')[0])
    groups = {who: what.strip().splitlines() for who, what in zip(parts[1::2], parts[2::2])}
    for label in groups:
        match = re.fullmatch(r'(.{2,}?)[이가]\s*신청하는 경우', label)
        if match and match[1] in question:
            return groups
    return {}


def _links(rows, evidence=()):
    by_id = {item['id']: item for item in evidence}
    unique = {}
    for row in rows:
        url = row['source']
        parts = urlsplit(url)
        if parts.scheme == 'https' and parts.netloc in _HOSTS:
            title = row['title'].split(' / ')[0].strip()
            source = unique.setdefault(url, {'title': title, 'url': url})
            if item := by_id.get(row.get('id')):
                fields = _official_fields(item)
                if fields:
                    source['facts'] = fields
    return list(unique.values())


def _suggestion(value, cited):
    """Only presentation metadata. An omission must come from an actually cited guide."""
    if not isinstance(value, dict):
        return {}
    out = {}
    guides = value.get('guides')
    if isinstance(guides, list) and 1 <= len(guides) <= 5 and all(
            isinstance(k, str) and re.fullmatch(r'[a-z][a-zA-Z]{1,30}', k) for k in guides):
        out['guides'] = list(dict.fromkeys(guides))
    benefit = value.get('benefit')
    if isinstance(benefit, str) and re.fullmatch(r'[a-z][a-zA-Z]{1,30}', benefit):
        out['benefit'] = benefit
    inquiry = value.get('inquiry')
    if (isinstance(inquiry, str) and re.fullmatch(r'[가-힣 .,·?‘’“”()]{8,160}', inquiry)
            and policy.safe_output(inquiry, asking=True)):
        out['inquiry'] = inquiry.strip()
    docs = value.get('omit')
    if isinstance(docs, list) and 1 <= len(docs) <= 3:
        names = {policy.compact(s) for s in docs if isinstance(s, str) and len(s) <= 48}
        matches = [entry for entry in omissions(cited) if policy.compact(entry['document']) in names]
        if matches:
            out['omissions'] = matches
    return {'suggestion': out} if out else {}


class _ScopeChange(Exception):
    """A relay disposition, never an answer or a tool instruction."""

    def __init__(self, focus=None):
        super().__init__()
        self.focus = focus


class _Decisions:
    """Only expose short, turn-local aliases. Neither free text nor a URL executes a tool."""

    def __init__(self, client, cancel, preview=None):
        self.client = client
        self.cancel = cancel
        self.preview = preview
        self.shown = ''
        self.sources, self.nodes, self.relations = {}, {}, {}
        self.allowed, self.options = [], []
        self.previous_queries = set()
        self.title = ''
        self.fallback_title = ''
        self.excluded_topics = []
        self.format_retry_used = False
        self.last_usage = None
        self.suggestion = None

    def _preview(self, prefix):
        if self.cancel.is_set():
            raise Cancelled()
        visible = _plain(prefix)
        if not visible:
            return
        # Check the whole prefix so a restricted word split across frames is still detected.
        if not policy.safe_output(prefix) or (visible != prefix and not policy.safe_output(visible)):
            raise RelayBlockedError('답변 내용을 확인할 수 없어요.')
        if not visible.startswith(self.shown):
            # Completing Markdown markup may change a preceding fragment.
            self._reset_preview()
        if len(visible) > len(self.shown):
            self.preview(visible[len(self.shown):])
            self.shown = visible

    def _reset_preview(self):
        if self.shown:
            self.shown = ''
            if not self.cancel.is_set():
                self.preview(None)

    def complete(self, messages, *, civic=True):
        self._reset_preview()
        decision = ''
        try:
            decision = self._complete(messages, civic=civic)
            return decision
        finally:
            if not decision:
                self._reset_preview()

    def _complete(self, messages, *, civic):
        if self.cancel.is_set():
            raise Cancelled()
        self.options = []
        self.suggestion = None
        if hasattr(self.client, 'schema') and getattr(self.client, 'model', '') != 'relay':
            self.client.schema = _decision_schema(self.allowed, self.sources, self.nodes, civic=civic)
        try:
            if self.preview is not None and getattr(self.client, 'model', '') == 'relay':
                raw = self.client.complete(messages, on_preview=self._preview)
            else:
                raw = self.client.complete(messages)
        except RelayFormatError:
            # A malformed generation can be corrected by the existing bounded controller.
            # Never replay authentication, safety, service or transport failures.
            if self.cancel.is_set():
                raise Cancelled() from None
            if not civic or self.format_retry_used:
                raise
            self.format_retry_used = True
            return ''
        if self.cancel.is_set():
            raise Cancelled()
        self.last_usage = self.client.last_usage
        try:
            # The relay removes "in" after validation. Other dispositions
            # must not reach the controller's action or metadata parser.
            if '"scope"' in raw:
                signal = json.loads(raw, object_pairs_hook=_unique_object)
                if (isinstance(signal, dict) and signal.get('scope') == 'mixed'
                        and set(signal) == {'scope', 'focus'}):
                    focus = signal['focus']
                    if (isinstance(focus, str) and 0 < len(focus) <= 700 and focus.isprintable()
                            and policy.safe_output(focus) and not re.search(r'[<>@]|(?:\d[ -]?){9}', focus)):
                        raise _ScopeChange(focus.strip())
                raise _ScopeChange()
            # Buttons belong to this UI only. Pass the unchanged question contract to the controller.
            options = None
            suggestion = None
            if '"options"' in raw or '"title"' in raw or '"suggestion"' in raw:
                wire = json.loads(raw, object_pairs_hook=_unique_object)
                title = wire.pop('title', None) if isinstance(wire, dict) else None
                if isinstance(wire, dict):
                    suggestion = wire.pop('suggestion', None)
                if isinstance(wire, dict) and wire.get('action') in ('ask_user', 'respond'):
                    if 'options' in wire['arguments']:
                        options = wire['arguments'].pop('options')
                        minimum = 2 if wire['action'] == 'ask_user' else 1
                        if not isinstance(options, list) or not minimum <= len(options) <= 4:
                            return ''
                        if not all(isinstance(x, str) and 1 <= len(x) <= 40
                                   and policy.safe_output(x, asking=True) for x in options):
                            return ''
                        if len({policy.compact(x) for x in options}) != len(options):
                            return ''
                raw = _json(wire)
            else:
                title = None
            obj = parse_decision(raw, set(self.sources), allow_ask='ask_user' in self.allowed)
            action, args = obj['action'], obj['arguments']
            if (action not in self.allowed or len(obj['checks']) > (4 if civic else 0)
                    or any(len(c['item']) > 220 or not policy.safe_output(c['item']) for c in obj['checks'])):
                return ''
            if action == 'ask_user':
                if not policy.safe_output(args['question'], asking=True) or len(args['question']) > 600:
                    return ''
            elif action == 'search':
                query = mask_input(args['query']).strip()
                if (not policy.safe_output(query) or len(query) > 300
                        or policy.compact(query) in self.previous_queries):
                    return ''
                args['query'] = query
            elif action == 'graph':
                if args.get('relation') and args['relation'] not in self.relations.get(args['target_id'], ()):
                    return ''
                args['target_id'] = self.nodes[args['target_id']]
                if 'destination_id' in args:
                    args['destination_id'] = self.nodes[args['destination_id']]
            elif action == 'respond':
                public = args['text']
                if not policy.safe_output(public) or len(public) > (4500 if civic else 1200):
                    return ''
                if civic and policy.intent(public) in ('인사', '일상'):
                    # A greeting can never carry a government source, even on an uncertain turn.
                    args['evidence_ids'] = []
                elif messages[0]['content'] in ('civic/4', 'route/4'):
                    self.suggestion = suggestion
            for item in [*obj['checks'], args]:
                if 'evidence_ids' in item:
                    item['evidence_ids'] = [self.sources[n] for n in item['evidence_ids']]
            self.title = policy.short_title(title) if action in ('respond', 'ask_user') else ''
            self.options = [x.strip() for x in options or [] if not policy.already_covered(x, self.excluded_topics)]
            if action == 'ask_user' and len(self.options) == 1:
                # A disambiguation needs a real choice. Free typing remains available.
                self.options.clear()
            return _json(obj)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            # The controller handles a bounded retry and never prints the response.
            return ''


class _Search:
    def __init__(self, retrieval, progress):
        self.retrieval = retrieval
        self.progress = progress
        self.preferred = ()
        self.validated = False

    @staticmethod
    def _direct(guides):
        return bool(guides) and (guides[0] in _PASSPORT_IDS or tuple(guides) in (
            ('moving-in',), _SUBMISSION, ('lease',), ('shop',), ('employment',),
            ('employment', 'employment-terms'), ('campus-bundle', 'university', 'transcript'),
        ))

    @staticmethod
    def _guides(query):
        """Identify relevant guides before deciding whether the general corpus is useful."""
        if passports := passport_guides(query):
            return passports
        if policy.basic_move(query):
            return ['moving-in']
        if policy.electronic_submission(query):
            return list(_SUBMISSION)
        key = policy.compact(query)
        guides = []
        if '확정일자' in key and not re.search(r'상가|사업자|사업장|사무실|점포|법인|금전|차용증', key):
            if '전입신고' in key or '전입신청' in key:
                guides.append('moving-in')
            guides.extend(_LEASE_DATE)
        # Only blank form requests are answered by the official attachment guide.
        # Disputes, signed copies and mixed requests still need general retrieval.
        if ('계약서' in key and not re.search(
                r'기존|분실|이미작성|다시받|계약했던|재교부|재발급|사본|확정일자|미작성|해지|위반|분쟁|신고|'
                r'원본|서명|효력|해고|미교부|부당|체불|임금|증명서|불법|등본|등기', key)
                and (re.search(r'양식|서식|표준|다운|어디서|어디에|어디로|첨부|파일|받고싶|받을수', key)
                     or re.fullmatch(r'(?:근로|노동|알바|주택|상가건물|상가|전세|월세|아파트|원룸)(?:임대차)?계약서', key))):
            if re.search(r'근로|노동|알바|아르바이트|고용|직장', key):
                guides.append('employment')
            if re.search(r'상가|점포|가게', key):
                guides.append('shop')
            elif re.search(r'주택|아파트|전세|월세|원룸|자취', key):
                guides.append('lease')
        if (re.search(r'근로계약|노동계약|알바계약|아르바이트계약', key)
                and re.search(r'확인|필수|항목|기재|명시|내용|살펴|체크|작성방법', key)
                and not re.search(r'미작성|위반|분쟁|해고|체불|불법|위약금', key)):
            guides.append('employment-terms')
        if re.search(r'탄소|환경|기후|온실가스|종이사용|이동을줄', key):
            guides.append('climate')
            if re.search(r'방법|활동|실천|민원|서류|이동|종이', key):
                guides.append('wallet')
        if '가족관계증명' in key or '가족관계등록' in key:
            guides.extend(('family', 'family-fee'))
        elif re.search(r'기본증명|혼인관계증명', key):
            guides.append('family')
        if _WebGraph._university_certificate(query):
            if '졸업' in key and '성적' in key:
                guides.append('campus-bundle')
            if '졸업' in key:
                guides.append('university')
            if '성적' in key:
                guides.append('transcript')
        return list(dict.fromkeys(guides))

    def _focused(self, query, guides):
        """Use a single known topic only when no other catalog record needs a search."""
        group = tuple(guides)
        if group not in (('university',), ('transcript',), ('employment-terms',),
                         ('family',), ('family', 'family-fee'), ('climate',), ('climate', 'wallet'),
                         _LEASE_DATE, ('moving-in', *_LEASE_DATE)):
            return False
        graph = self.retrieval.graph
        if not isinstance(graph, _WebGraph):
            return False
        services = graph._services(query)
        if group[0] == 'family':
            return len(services) == 1 and services[0]['label'] in ('가족관계증명서', '기본증명서', '혼인관계증명서')
        return not services

    def _rank_guides(self, query, guides):
        if len(guides) < 2:
            return tuple(guides)
        passages = [_SUPPLEMENT[k]['title'] + '\n' + _SUPPLEMENT[k]['text'] for k in guides]
        scores = dict(zip(guides, self.retrieval.score_passages(query, passages), strict=True))
        return tuple(sorted(scores, key=scores.get, reverse=True))

    def run(self, arguments, *, initial=False):
        query = _search_text(mask_input(arguments['query']))
        guides = self._guides(query)
        direct = self._direct(guides)
        if direct or (initial and self._focused(query, guides)):
            if not direct and len(guides) > 1:
                self.progress('rerank')
            self.preferred = tuple(guides) if direct else self._rank_guides(query, guides)
            return {'tool': 'search', 'status': 'ok', 'relations': [],
                    'evidence': [_SUPPLEMENT[k] for k in self.preferred], 'metadata': {'candidate_count': len(guides)}}
        if not self.validated and hasattr(self.retrieval, 'validate'):
            self.retrieval.validate()
            self.validated = True
        result = self.retrieval.search({'query': query}, progress=self.progress)
        self.preferred = ()
        rows = result.get('evidence', [])
        if result.get('status') == 'error':
            return result
        best = rows[0].get('metadata', {}).get('bge_relevance') if rows else None
        # Keep complementary guides together, in the same order as the focused path.
        self.preferred = self._rank_guides(query, guides)
        if best is not None and best < _RELEVANCE_FLOOR:
            # An exact catalog match can still supply a reliable portal guide.
            return {**result, 'status': 'no_results', 'evidence': []}
        return result


class WebAgent(InteractiveAgent):
    """Keep shared weights outside of each conversation and traces outside the UI."""

    def __init__(self, retrieval, client, store, history, progress, cancel: Event, *, topics=(), preview=None):
        self.progress, self.cancel = progress, cancel
        self.history, self.prior_requests = [], []
        for index, message in enumerate(history[-8:], start=-len(history[-8:])):
            content = mask_input(message['content']).replace('\x00', '').strip()
            if not content or policy.restricted(content):
                continue
            if message['role'] == 'user':
                if policy.intent(content) == '민원':
                    self.prior_requests.append(content[:140])
            if index >= -4:
                self.history.append({'role': message['role'], 'content': content[:700]})
        self.retrieval = retrieval
        self.topics = list(dict.fromkeys(
            t.strip() for t in topics[-12:] if 1 < len(t.strip()) <= 100 and policy.safe_output(t)
        ))
        self.previous = ''
        self.lookup = ''
        # Even loading the service graph allocates memory. Defer it until we need documents.
        tools = {'search': _Search(retrieval, self._step), 'graph': None}
        super().__init__(_Decisions(client, cancel, preview), tools, store=store,
                         config=AgentConfig(max_tool_calls=4, max_model_calls=5, max_evidence_chars=9500))

    def _request_context(self, data):
        # Independent of retrieval focus: a new service can be part of the same errand.
        present = {m['content'][:140] for m in self.history if m['role'] == 'user'}
        earlier = [q for q in self.prior_requests if q and q not in present]
        if earlier:
            data['앞선 요청'] = earlier[-4:]

    def _step(self, stage):
        if self.cancel.is_set():
            raise Cancelled()
        self.progress(stage)

    def _finish(self, state, status, text, *, decision=None):
        # Raise while reply() still owns its claim. A failed call should release
        # the checkpoint for retry, not consume the user's only clarification.
        if status not in ('responded', 'needs_information'):
            if self.client.client.last_error:
                raise self.client.client.last_error
            raise ModelError('안내 내용을 확인하지 못했어요. 질문을 조금 더 구체적으로 적어 주세요.')
        return super()._finish(state, status, text, decision=decision)

    def _execute(self, state, action, arguments, initial_result=None):
        if initial_result is None:
            if action == 'graph':
                relation = arguments.get('relation')
                self._step({'REQUIRES': 'paperwork', 'GROUNDED_BY': 'law',
                            'HANDLED_BY': 'office'}.get(relation, 'graph'))
            else:
                self._step('resume' if state.get('clarifications') else 'review')
                # A follow-up tool query can omit the subject, even after a checkpoint reload.
                latest = state.get('latest_result') or {}
                if (any(row['id'] in _PASSPORT_IDS for row in latest.get('evidence', ()))
                        and policy.passport_followup(arguments['query'])):
                    arguments = {'query': '여권 ' + arguments['query']}
        super()._execute(state, action, arguments, initial_result)
        if self.cancel.is_set():
            raise Cancelled()
        if state['latest_result']['status'] == 'error':
            raise SearchUnavailable()
        preferred = self.tools['search'].preferred
        if _Search._direct(preferred):
            return
        if self.tools['graph'] is None:
            self.tools['graph'] = self.retrieval.graph
        graph = self.tools['graph']
        # Read the authoritative guide on a unique service match, including a clarified name.
        if (action == 'search' and not state.get('focus') and hasattr(graph, 'matched_service')
                and state['tool_calls'] < self.config.max_tool_calls):
            # An inherited service still needs a fresh supporting hit from the graph.
            query = state['question'] if initial_result is not None and self.previous else arguments['query']
            if state.get('clarifications') and state.get('subject_missing'):
                query = state['clarifications'][-1]['user_reply']
            focus = graph.matched_service(query, self.previous, state['latest_result']['evidence'])
            if focus:
                self._read_service(state, focus)
            elif hasattr(graph, 'named_services') and not state.get('combined'):
                names = graph.named_services(query)
                # Reserve one tool use for a model-directed follow-up. Do not
                # arbitrarily choose a pair when more than two aliases match.
                if len(names) == 2 and state['tool_calls'] + 2 < self.config.max_tool_calls:
                    self._read_pair(state, names)

    def _read_service(self, state, focus):
        state['focus'] = focus
        self.client.fallback_title = policy.short_title(focus['label'])
        self._execute(state, 'graph', {'mode': 'direct', 'target_type': 'node', 'target_id': focus['id']})

    def _read_pair(self, state, names):
        combined = []
        for node in names:
            self._execute(state, 'graph', {'mode': 'direct', 'target_type': 'node', 'target_id': node})
            combined.extend(row['id'] for row in state['latest_result']['evidence'] if _official_fields(row))
        state['combined'] = combined
        state['combined_at'] = state['tool_calls']

    def _messages(self, state):
        latest = state['latest_result']
        preferred = self.tools['search'].preferred
        applicants = state['question'] + ' ' + ' '.join(c['user_reply'] for c in state.get('clarifications', []))
        for key in preferred:
            state['evidence'][key] = _SUPPLEMENT[key]
        focus = state.get('focus')
        checked = [eid for check in state['checks'] for eid in check['evidence_ids']]
        order = [row['id'] for row in latest['evidence']] + checked + list(state['evidence'])
        guide_docs = {row.get('document_id') for row in latest['evidence']
                      if latest['tool'] == 'graph' and row['source'].startswith(('https://www.gov.kr/', 'https://m.gov.kr/'))}
        # Keep the initial context focused. All retrieved evidence is retained
        # for later searches, explicit graph reads and follow-up questions.
        first_pass = not state.get('feedback') and all(
            h['tool'] == 'search' or (focus and h['arguments'].get('mode') == 'direct')
            for h in state['history']) and sum(h['tool'] == 'search' for h in state['history']) <= 1
        if preferred or (first_pass and guide_docs and focus):
            order = [*preferred, *([row['id'] for row in latest['evidence']] if guide_docs and focus else [])]
        else:
            order = [*preferred, *order]
        if state.get('combined') and not state['feedback'] and state['tool_calls'] == state.get('combined_at', 3):
            if len(state['combined']) >= 2:
                order = [*state['combined'], *preferred]
            else:
                order = [*state['combined'], *preferred, *order]
        selected, seen = [], set()
        # A first pass needs only a few top passages. Leave room for connected evidence on retries.
        budget = 5200 if first_pass else self.config.max_evidence_chars
        for key in dict.fromkeys(order):
            item = state['evidence'][key]
            if policy.restricted(item['title'] + '\n' + item['text']):
                continue
            if focus and key not in _SUPPLEMENT and item['source'].startswith(('https://www.gov.kr/', 'https://m.gov.kr/')):
                if item.get('document_id') != focus['document_id'] or (
                        item.get('document_id') in guide_docs and 'chunk_ids' not in item):
                    continue
            if urlsplit(item['source']).netloc == 'www.seongnam.go.kr' and '성남' not in state['question']:
                continue
            item = {**item, 'text': _excerpt(item, applicants, full=not first_pass)}
            signature = (item['source'], item['text'])
            if signature in seen:
                continue
            seen.add(signature)
            cost = len(item['text']) + len(item['title'])
            if cost > budget or len(item['title']) > 500:
                continue
            budget -= cost
            selected.append(item)
            if len(selected) >= (4 if first_pass else 8):
                break
        self._step('repair' if state.get('feedback') else _topic_stage(applicants, selected))
        refs = {str(i): row['id'] for i, row in enumerate(selected, 1)}
        self.client.sources = refs
        state['supplied_ids'] = set(refs.values())
        state['seen_ids'].update(state['supplied_ids'])
        allowed = ['respond']
        nodes = []
        if (state['tool_calls'] < self.config.max_tool_calls
                and state['model_calls'] + 1 < self.config.max_model_calls):
            allowed.extend(['search', 'graph'])
            if (not preferred or guide_docs) and (selected or focus):
                nodes = self.tools['graph'].observe(state['question'], selected, state['graph_candidates'],
                                                   state['checks'], latest)
                if focus:
                    nodes = [focus] + [node for node in nodes if node['id'] != focus['id']]
                nodes = [n for n in nodes if len(n['label']) <= 150 and not policy.restricted(n['label'])][:8]
                if focus and first_pass:
                    nodes = nodes[:1]
            if not nodes:
                allowed.remove('graph')
            state['graph_candidates'] = nodes
            if state.get('ask_allowed'):
                allowed.append('ask_user')
        self.client.allowed = allowed
        self.client.nodes = {f'N{i}': row['id'] for i, row in enumerate(nodes, 1)}
        self.client.relations = {key: row['relations'] for key, row in zip(self.client.nodes, nodes)}
        self.client.previous_queries = {policy.compact(h['arguments']['query']) for h in state['history']
                                        if h['tool'] == 'search'}
        data = {
            '자료': [{'번호': n, '제목': row['title'], '본문': row['text']} for n, row in zip(refs, selected)],
            '연결 목록': [{'target_id': key, '이름': row['label'], '종류': row['type'], '관계': row['relations']}
                          for key, row in zip(self.client.nodes, nodes)],
            '조회 이력': [{'행동': h['tool'], '결과': h['status'],
                          '대상': h['arguments'].get('query', h['arguments'].get('relation', '본문'))}
                         for h in state['history']],
            '확인한 연결': [[e['from_label'], e['relation'], e['to_label']] for e in latest['relations']],
            '확인 항목': [c['item'] + ' · ' + c['status'] for c in state['checks']],
            '가능한 행동': allowed,
        }
        if focus:
            data['현재 민원'] = focus['label']
        for n, row in zip(refs, selected):
            fields = _official_fields(row)
            if fields:
                if groups := _submission_groups(row['text'], applicants):
                    fields['제출 서류'] = groups
                data.setdefault('발급 안내', []).append({'자료': n, '발급처': '정부24', **fields})
        data['최근 대화'] = self.history
        self._request_context(data)
        if self.client.excluded_topics:
            data['이미 안내한 자료'] = self.client.excluded_topics
        if state['feedback']:
            data['재시도'] = True
        data.update({'질문': state['question'], '보충 답변': state.get('clarifications', [])})
        rows = build_messages(self.client.client, 'civic', data)
        state['input_chars'] = sum(len(m['content']) for m in rows)
        return rows

    def _pause(self, state, question, source='model'):
        self._step('clarify')
        # A pending session needs facts and counters, not duplicate raw inputs or model outputs.
        state['events'] = [e for e in state['events'] if e['stage'] == 'tool_result']
        result = super()._pause(state, question, source)
        if self.client.options:
            result['options'] = self.client.options
        return result

    @staticmethod
    def _plain_reply(text, session=None, title='이음이와 대화', options=()):
        return {'answer': _plain(text), 'sources': [], 'laws': [], 'steps': [],
                'status': 'responded', 'sessionId': session, 'title': title,
                **({'options': options} if options else {})}

    def _dialogue(self, text, kind):
        """Generate the actual response, clarification or query without loading retrieval weights."""
        route = kind == '의도 확인'
        self.client.allowed = ['respond', 'search', 'ask_user'] if route else ['respond']
        self._step('intent' if route else 'dialogue')
        history = self.history if route else self.history[-2:] if kind == '일상' else []
        data = {'대화 유형': kind, '가능한 행동': self.client.allowed, '자료': [],
                '최근 대화': [{'role': row['role'], 'content': row['content'][:240]} for row in history]}
        if route:
            self._request_context(data)
            if self.topics:
                data['이미 안내한 자료'] = self.topics
            context = ''
            if policy.correction(text) or policy.alternatives(text) or policy.followup(text):
                prior = [m['content'] for m in reversed(history) if m['role'] == 'user']
                context = next((q for q in prior if policy.subject(q)), '')
                if not context:
                    context = self.topics[-1] if self.topics else next(iter(prior), '')
            titles = _catalog_titles(self.retrieval, text, self.client.excluded_topics, context=context)
            if titles:
                data['자료 목차'] = titles
        data['질문'] = text
        raw = self.client.complete(build_messages(self.client.client, 'route' if route else 'dialogue', data),
                                   civic=False)
        if not raw:
            # Never replace a failed model decision with a canned answer or guessed choices.
            raise ModelError('답변 형식을 확인하지 못했습니다.')
        return json.loads(raw)

    def _passport_context(self, text):
        """Use the user's subject and selected condition, never an assistant's prose."""
        if not policy.passport_followup(text):
            return ''
        conditions = []
        for row in reversed(self.history):
            if row['role'] != 'user':
                continue
            topic = row['content']
            if passport_guides(topic):
                return ' '.join([topic[:120], *reversed(conditions)])
            if policy.passport_followup(topic):
                conditions.append(topic)
            elif policy.intent(topic) in ('민원', '의도 확인'):
                return ''
        # The UI keeps only two turns but supplies the titles of previously cited documents.
        if self.topics and self.topics[-1] in _PASSPORT_TITLES:
            return ' '.join([self.topics[-1], *reversed(conditions)])
        return ''

    def _start_search(self, text, prior, query):
        # A separate intent decision, when needed, counts towards the same model-call budget.
        if not query and not self.previous and prior:
            guides = _Search._guides(text)
            subject = policy.subject(prior[0])
            if (not guides and subject and policy.followup(text)
                    and _Search._direct(_Search._guides(text + ' ' + subject))):
                self.previous = subject
            elif not guides or (not _Search._direct(guides) and policy.followup(text)):
                self.previous = self.retrieval.graph.followup_context(text, prior)
        terms = query or text
        if self.previous and self.previous not in terms:
            terms += ' ' + self.previous
        self._step('search')
        self.lookup = _search_text(mask_input(terms))
        return self.start(text, session_id=token_urlsafe(24))

    def _initial_lookup(self, state):
        """Avoid ranking unrelated chunks when the first prompt uses known guides only."""
        query = self.lookup
        key = policy.compact(query)
        routine = (not self.previous and not self._routed and query == state['question']
                   and not re.search(r'법적|법령|법률|시행령|근거|조문|제\d+조|규칙|과태료|예외|위임|대리|대신|거부|오류', key))
        if (routine
                and re.search(r'발급|신청|인터넷|온라인|방문|수수료|비용|준비물|구비서류|처리기간', key)
                and not _Search._guides(query)):
            graph = self.retrieval.graph
            services = graph.portal_services(query) if isinstance(graph, _WebGraph) else []
            if services:
                self.tools['graph'] = graph
                if len(services) == 1:
                    self._read_service(state, services[0])
                else:
                    self._read_pair(state, [s['id'] for s in services])
                supplied = {row.get('document_id') for row in state['evidence'].values()
                            if _official_fields(row) and not policy.restricted(row['title'] + '\n' + row['text'])}
                if all(s['document_id'] in supplied for s in services):
                    return
        initial = self.tools['search'].run({'query': query}, initial=routine)
        self._execute(state, 'search', {'query': query}, initial)

    def _state(self, question):
        state = super()._state(question)
        if getattr(self, '_routed', False):
            state['model_calls'] = 1
        return state

    def _focus_history(self, text, alternatives):
        """Keep the latest subject and its follow-ups; assistant wording cannot select a service."""
        subject = policy.subject(text)
        previous = ''
        for i in range(len(self.history) - 1, -1, -1):
            row = self.history[i]
            if row['role'] != 'user' or not (name := policy.subject(row['content'])):
                continue
            if not previous:
                previous = name
                start = i
            elif previous != name:
                self.history = self.history[start:]
                break
        changed = bool(subject and previous and subject != previous and not alternatives)
        if changed:
            self.history = []
            self.topics = []
        elif policy.correction(text):
            # A rejected interpretation must not become a fact in the next prompt.
            self.history = [m for m in self.history if m['role'] == 'user']
        return changed

    def _refocus(self, signal, state):
        # Run once inside the original session claim. Retain the budgets,
        # discard all prior queries, documents, aliases and generated fields.
        if (not signal.focus or self._clean_question or state['model_calls'] >= self.config.max_model_calls
                or state['tool_calls'] >= self.config.max_tool_calls):
            raise _ScopeChange()
        self._clean_question = signal.focus
        self.history, self.prior_requests, self.topics = [], [], []
        self.previous = self.lookup = ''
        self.client = _Decisions(self.client.client, self.cancel, self.client.preview)
        self.tools['search'] = _Search(self.retrieval, self._step)
        clean = super()._state(signal.focus)
        for key in ('session_id', 'ask_allowed', 'model_calls', 'tool_calls'):
            clean[key] = state[key]
        self._execute(clean, 'search', {'query': _search_text(signal.focus)})
        return super()._loop(clean)

    def _loop(self, state):
        try:
            if self.lookup and state['latest_result'] is None:
                self._initial_lookup(state)
            return super()._loop(state)
        except _ScopeChange as signal:
            return self._refocus(signal, state)

    def chat(self, question: str, session_id: str | None = None):
        self._clean_question = None
        try:
            reply = self._chat(question, session_id)
        except _ScopeChange:
            # reply() has released any pending clarification for another attempt.
            return {**self._plain_reply(policy.REDIRECT, session_id), 'contextQuestion': None}
        if self._clean_question:
            reply['contextQuestion'] = self._clean_question
        return reply

    def _chat(self, question, session_id):
        if self.cancel.is_set():
            raise Cancelled()
        text = mask_input(question).replace('\x00', '').strip()[:2000]
        kind = policy.intent(text)
        if kind == '보호' or not text:
            raise _ScopeChange()
        waiting = bool(session_id and self.store.pending_question(session_id))
        alternatives = policy.alternatives(text)
        changed = self._focus_history(text, alternatives)
        if policy.correction(text) or alternatives or (waiting and changed) or (not changed and policy.followup(text)):
            self.prior_requests.clear()
        # Do not submit a change of subject as the answer to an unrelated pending question.
        superseded = session_id if waiting and (changed or alternatives) else None
        if superseded:
            waiting = False
            session_id = None
        prior = [m['content'] for m in reversed(self.history)
                 if m['role'] == 'user' and policy.intent(m['content']) == '민원']
        # A previous passport request is not a generic fallback for a new service.
        if prior and passport_guides(prior[0]):
            prior = []
        correction = policy.correction(text) and not policy.subject(text)
        self.previous = '' if waiting or alternatives or correction else self._passport_context(text)
        if self.previous and re.search(r'온라인|인터넷|모바일|준비|서류|신청|발급|사진|분실|갱신', text):
            self.previous = re.sub(r'비용|수수료|얼마|금액|요금|가격|무료', '', self.previous)
        result, query = None, ''
        self._routed = False
        if alternatives:
            self.client.excluded_topics = self.topics
        ambiguous = (policy.unspecified_document(text) and not _Search._guides(text)
                     and not (prior and policy.unspecified_document(prior[0])))
        if not waiting and (correction or ambiguous or policy.needs_context(text)
                            or ('계약서' in policy.compact(text) and not _Search._guides(text))):
            kind = '의도 확인'
        followup = self.previous or (prior and policy.followup(text) and not alternatives)
        if kind in ('인사', '감사', '일상', '서비스 소개', '이용 방법') or (
            not waiting and not followup and kind == '의도 확인'
        ):
            try:
                decision = self._dialogue(text, kind)
            except _ScopeChange as signal:
                result = self._refocus(signal, {'session_id': token_urlsafe(24), 'ask_allowed': True,
                                                'model_calls': 1, 'tool_calls': 0})
                if waiting:
                    superseded = session_id
            if result is None and decision['action'] == 'respond':
                if superseded:
                    self.store.finish(superseded)
                reply = self._plain_reply(decision['arguments']['text'], session_id if waiting else None,
                                          self.client.title or '이음이와 대화', self.client.options)
                if kind == '의도 확인':
                    reply.update(_suggestion(self.client.suggestion, []))
                return reply
            if result is None:
                self._routed = True
                if decision['action'] == 'ask_user':
                    state = self._state(text)
                    state.update(session_id=token_urlsafe(24), subject_missing=True)
                    result = self._pause(state, decision['arguments']['question'], source='model')
                else:
                    query = decision['arguments']['query']
        if result is None:
            # A preceding greeting is never a search hint or evidence for a civic question.
            context, include = [], True
            for row in self.history:
                if row['role'] == 'user':
                    include = policy.intent(row['content']) in ('민원', '의도 확인')
                if include:
                    context.append(row)
            self.history = context
            if waiting:
                try:
                    result = self.reply(session_id, text)
                except SessionError:
                    result = None
            if result is None:
                result = self._start_search(text, prior, query)
        if self.cancel.is_set():
            if result['status'] == 'waiting_for_user':
                self.store.finish(result['session_id'])
            raise Cancelled()
        if superseded:
            self.store.finish(superseded)
        waiting = result['status'] == 'waiting_for_user'
        if not waiting:
            self._step('check')
        sources = _links(result.get('sources', []), result.get('evidence', []))
        trace = []
        for event in result['events']:
            if event['stage'] == 'tool_result' and not event['cached']:
                tool = event['result']
                trace.append({'tool': tool['tool'], 'count': len(tool['evidence']),
                              'candidates': tool.get('metadata', {}).get('candidate_count', 0)})
        laws = related_laws(sources, getattr(self.tools['graph'], 'citations', {})) if sources else []
        cited = {row['id'] for row in result.get('sources', [])}
        extras = _suggestion(self.client.suggestion, [row for row in result.get('evidence', [])
                                                      if row['id'] in cited]) if result['status'] == 'responded' else {}
        return {
            'answer': _plain(result['question'] if waiting else result['text']),
            'title': self.client.title or self.client.fallback_title or ('민원 종류 확인' if waiting else '민원 상담'),
            'sources': sources, 'laws': laws, 'status': result['status'], 'sessionId': result.get('session_id'),
            'steps': trace, **extras, **({'options': self.client.options} if self.client.options else {}),
        }
