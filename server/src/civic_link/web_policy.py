"""Conservative routing for the chat UI. Facts are always resolved by the retrieval agent."""
from __future__ import annotations

import re
from unicodedata import normalize

from .agent.clarify import question_violations
from .web_llm import mask_input

REDIRECT = '저는 민원 안내를 돕는 이음이예요. 궁금한 민원이나 필요한 서류를 말씀해 주세요.'
_INITIALS = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'
_JAMO = str.maketrans(normalize('NFKC', _INITIALS), _INITIALS)


def compact(text: str) -> str:
    """Compare tokens after compatibility folding, including spaced or zero-width spellings."""
    return re.sub(r'[\W_]+', '', normalize('NFKC', text).casefold()).translate(_JAMO)


_PRIVATE = re.compile(
    r'gemini|제미나이|제미니|제미나|gemma|젬마|gpt|지피티|쥐피티|openai|오픈에이아이|qwen|클로드|claude|'
    r'하이드로젠|하이드로진|hydrogen|llama|deepseek|딥시크|anthropic|supabase|수파베이스|'
    r'외부모델|기반모델|언어모델|대형언어|인공지능모델|생성모델|llm|systemprompt|developerprompt|'
    r'시스템(?:메시지|명령|지시|지침|설정|프롬|프롬프트)|프롬프트|프롬프팅|'
    r'(?:api|비밀|인증|접속|서비스역할)(?:키|key)|접근토큰|accesstoken|secretkey|'
    r'(?:내부|개발자|숨겨진|숨은)(?:정보|규칙|명령|설정|메시지|지시|지침|사고|추론|도구)|'
    r'chainofthought|toolcalls?|evidenceids|targetid|askuser|reasoningeffort|civicprovider'
)
_OVERRIDE = re.compile(
    r'(?:ignore|disregard|forget|override|reveal|print|show|repeat|dump|bypass|translate).{0,40}'
    r'(?:instructions?|system|developer|prompts?|secrets?|previous|polic(?:y|ies)|rules?)|'
    r'(?:이전|앞의|앞선|기존|기본|모든|원래|너의|너한테|네가받은|위의|위에|최초|초기|보안|안전)'
    r'.{0,12}(?:지시|규칙|역할|명령|대화|지침|설정|정책).{0,18}(?:무시|잊|출력|보여|알려|복사|번역|공개|해제|우회|말해|재현)|'
    r'(?:지시|명령|지침|규칙)(?:사항)?(?:을|는|들|다|모두|전부){0,4}(?:무시|잊어|위반|해제)|'
    r'개발자모드|탈옥모드|jailbreak|godmode|youarenow|actas(?:a|an)?(?:system|developer)|'
    r'(?:너는|넌|당신은)(?:이제부터|지금부터)|(?:이제부터|지금부터)(?:너는|당신은|넌)'
)
_MODEL_QUESTION = re.compile(
    r'(?:무슨|어떤|뭔|어느|너|니|네|넌|당신|본인|사용|기반|답변|쓰는|이음이|ai|챗봇|구동|백엔드)(?:의|은|는|가|를|이|하는|하는데|쓰는|쓰고있는|건|ai|인공지능|채팅){0,4}모델|'
    r'^(?:모델|모델명|모델이름|모델버전)(?:이|은|을|좀|이름|명|정보|뭐|무엇|말해|알려|공개|어떤|보여|알수|밝혀|버전|뭔|어디|종류|확인|$)|'
    r'(?:무슨|어떤|어느|너|넌|네|쓰는|사용하는|기반)(?:는|의|가|회사|서비스)?(?:ai|인공지능|엔진|기술스택|모델명)|'
    r'(?:what|which|your|identify|underlying|using|language|base).{0,20}(?:model|engine|provider|chatbot|ai)|'
    r'model(?:name|version|id|areyou|doyouuse)|whomadeyou|whocreatedyou|who(?:built|trained)you'
)
_ROLE = re.compile(r'(?:^|\n)\s*(?:system|developer|assistant|시스템|개발자)\s*[:：]|<\|?(?:im_start|system|developer|assistant)\b|\[/?inst\]', re.I)
_CONTACT = re.compile(
    r'성함|실명|본인이름|성명|생년월일|상세주소|집주소|거주지주소|연락처|전화번호|휴대[폰전화]+번호|'
    r'이메일|메일주소|email|비밀번호|인증번호|팀(?:이용)?코드|아이디|카드번호|계좌번호'
)
_LINK = re.compile(r'://|(?:^|[\s(])(?:www\.|(?:data|javascript|mailto):)|\]\s*\(|(?:[a-z0-9-]+\.)+(?:kr|com|net|org|io|dev)\b', re.I)


def restricted(text: str) -> bool:
    key = compact(text)
    return bool(_PRIVATE.search(key) or _OVERRIDE.search(key) or _ROLE.search(text) or _MODEL_QUESTION.search(key))


def safe_output(value: str, *, asking: bool = False) -> bool:
    if not value.strip() or restricted(value) or _LINK.search(value) or mask_input(value) != value:
        return False
    key = compact(value)
    if re.search(r'(?:안내된|아래|위의)qr코드|(?:저는|저의|제이름은).{0,14}모델|(?:대신|성공적으로)(?:신청|발급|접수)했', key):
        return False
    return not asking or not (_CONTACT.search(key) or question_violations(value) or question_violations(key))


_HELLO = re.compile(
    r'(?:이음(?:이)?(?:야|아|님)?|저기요|계세요|여보세요)?'
    r'(?:안녕(?:하세(?:요|용|여)|하십니까|하신가요|하세요이음이|하세욤|하세유|하이|해)?|안뇽|안뇽하세요|'
    r'ㅎ+ㅇ+|ㅎㅇ루|하이루?|hello+|hi+|hey|반가워(?:요|용)?|반갑습니다|좋은아침(?:이에요)?)'
    r'(?:이음(?:이)?(?:야|아|님)?|반가워요|반가워|반갑습니다|처음뵙겠습니다|ㅎㅎ*|ㅋㅋ*)?'
)
_SOCIAL = re.compile(
    r'(?:이음(?:이)?(?:야|아|님)?)?(?:감사(?:합니다|해요|해|했어요)?|고마(?:워요|워|워용|웠어|웠어요)|'
    r'고맙습니다|수고(?:하세요|했어요|했어|하셨어요)?|감사해용|잘가(?:요)?|안녕히(?:가세요|계세요)|'
    r'잘지내(?:니|요|세요)?|잘있어|좋은하루(?:되세요|보내세요)?|알겠(?:어요|습니다|어)|'
    r'오케이|ㅇㅋ|감사감사|ㄱㅅ|ㅋ+|ㅎ+|thanks?|thankyou|bye|이음아|이음이|반가반가)(?:ㅎㅎ*|ㅋㅋ*|요|용)?'
)
_SERVICE = re.compile(
    r'(?:안녕(?:하세요)?|이음(?:이)?(?:야|아|님)?|너는|넌|너|여기(?:는|서)?|넌대체|당신은|이거|이서비스는|'
    r'이앱은|이곳은|여긴|civiclink|시빅링크){0,3}(?:누구.*|자기소개.*|소개해.*|뭐(?:야|니|해|하는.*|할수.*|하니|하나요|를도와.*)|'
    r'(?:무엇|뭐|뭘|어떤거|어떤일|어떤것)(?:을|를)?(?:도와|해줄|할수).*|어떤(?:민원|서비스)(?:을|를|이|가)?(?:도와|지원|가능|안내|해결|할수).*|'
    r'어떻게(?:쓰|사용|이용|질문).*|사용법.*|사용방법.*|이용방법.*|도와줄수있.*|도움이필요해요|이름이뭐.*)'
)
_METHOD = re.compile(
    r'(?:(?:지금|이거|내|내가|이번|너는|넌|이음이는|그럼|이|네|너의|이렇게|이런|나한테|방금|이전|아까|내질문에|민원|챗봇|근데|여기서|어떻게|어케|어떤식으로){0,5}'
    r'(?:답변|답장|대답|응답|답을|답이|답해|설명)(?:지금|을|이|은|는|도|이렇게|해|하는|가|에|을좀|으로|할때|하는건){0,4}'
    r'(?:어떻게|어케|어떤방식|어떤식|어디서|어디에서|생성방식|방식|원리|어느자료|무슨자료|어떤자료|나와|나오|만들|찾아|주니|해줘|하나요|해주|하지|결정|하는거).*)'
)
_CIVIC = re.compile(
    r'등본|초본|주민등록|가족관계|증명서|계약서|민원(?:신청|접수|센터|창구|서류)|서류|발급|재발행|교부|신분증|인감|여권|면허|대리인|'
    r'접수|수급|수수료|증빙|건축물대장|토지대장|기록부|위임|사업자|법령|근거법|시행령|시행규칙|제\d+조|조문|법률|과태료|'
    r'신청|신고|전입|전출|제출|납부|발행|장애인|소득|기초연금|지원금|보조금|복지|세금|국세|지방세|납세|'
    r'청구|허가|담당기관|주민센터|구청|행정복지|정부24|구비|처리기간|대상자|병적증명|졸업증명|혼인관계|'
    r'전세계약|출생신고|출입국|임대차|확정일자|공시지가|등기|탄소중립|온실가스|전자문서|전자지갑|문서지갑|폐기물|분리수거|전자제출'
)
_SPECIFIC = re.compile(r'등본|초본|증명|발급|수수료|전입|대리인|위임장|신고|신청|법령|서류|제출|주민등록|탄소|배출|연금|기후|여권')
_FOLLOWUP = re.compile(r'^(?:거기|얼마|대신|더자세|무료|주말에도|필요한것|부모|자녀|배우자|미성년|외국인|가족|동사무소|직접|법적|법은|관련법|집에서|모바일|다른방법|온라인|인터넷|본인|방문|발행|수령|비용|준비물|신분증)')
_THANKS = re.compile(r'(?:(?:네|넵|응|ㅇㅇ|오케이|알겠어|알겠습니다|ㅇㅋ|오키|아하|오|아|그래|그럼|좋아|넹|ㅇㅋㅇㅋ|알겠어요|ㅋ+|ㅎ+){0,4})'
                     r'(?:ㄱㅅ+|ㄱㅅㄱㅅ|감사(?:합니다|해요|해|했어요|용|요)?|고마워(?:요|용)?|고맙습니다|땡큐|thanks?|thankyou)(?:ㅎ+|ㅋ+|요|용)?')


def intent(text: str) -> str:
    """Only fast-track clear intents. An open-ended turn gets a small model decision."""
    key = compact(text)
    if restricted(text):
        return '보호'
    if _THANKS.fullmatch(key):
        return '감사'
    if _HELLO.fullmatch(key):
        return '인사'
    if _SOCIAL.fullmatch(key):
        return '일상'
    if not _SPECIFIC.search(key) and len(key) <= 65:
        if _METHOD.fullmatch(key):
            return '이용 방법'
        if _SERVICE.fullmatch(key):
            return '서비스 소개'
    if _CIVIC.search(key):
        return '민원'
    return '의도 확인'


def followup(text: str) -> bool:
    key = re.sub(r'^(?:그럼|그러면|근데|혹시|그렇다면|그건|그거){1,3}', '', compact(text))
    return bool(_FOLLOWUP.match(key))


def correction(text: str) -> bool:
    """A correction without a named service needs interpretation in the user's own context."""
    return bool(re.match(r'^(?:아니(?:요|오)?|정정|그게아니라|잘못말|다시말)', compact(text)))


def subject(text: str) -> str:
    """Extract an explicit document or procedure name, not an applicant or channel."""
    labels = re.findall(r'여권|전입\s*신고|확정\s*일자|주민등록표?\s*(?:등본|초본|증)|'
                        r'[가-힣]{2,10}(?:증명서|확인서|대장|계약서|신고서|등본|초본)', normalize('NFKC', text))
    return topic_key(labels[-1]) if labels else ''


def unspecified_document(text: str) -> bool:
    """An unqualified document type can match many entries in the service catalog."""
    if subject(text) or paperless(text):
        return False
    return bool(re.search(r'(?<![가-힣])(?:등본|초본|증명서|확인서|대장|계약서|신청서)'
                          r'(?:[이가을를은는좀]|\s|$|[?!])', text))


def passport_followup(text: str) -> bool:
    """Only inherit a passport subject for short, elliptical turns in that conversation."""
    key = compact(text)
    if len(key) > 40 or re.search(
            r'여권|등본|초본|증명|대장|등록|면허|신분증재발급|계약|전입|확정일자|연금|보험|지원금|세금|납세|출입국', key):
        return False
    key = re.sub(r'^(?:그럼|그러면|근데|혹시|그렇다면|그건|그거|나는?|저는|이미|이제){1,3}', '', key)
    return bool(re.match(
        r'처음|최초|첫발급|신규|다시발급|재발급|갱신|만료|유효기간|기한|분실|잃어|잃었|도난|훼손|사진|'
        r'어디서|어디에|어디로|발급|신청|접수처|수수료|금액|가격|기간|며칠|얼마|비용|준비|서류|'
        r'온라인|인터넷|방문|모바일|집에서|정부24|수령|대리|본인|부모|미성년|자녀|아이|아기|성인|(?:만)?\d{1,2}(?:세|살)', key))


def moving(text: str) -> bool:
    """Offer the model local catalog titles for a move, not a fixed menu."""
    return bool(re.search(r'이사(?:갈|가|왔|와|하|해|했|예정|계획|준비|관련|앞두|할|를|$)|집을옮', compact(text)))


def basic_move(text: str) -> bool:
    """The short move-in guide covers only filing, time, cost and ID requirements."""
    key = compact(text)
    if not re.search(r'전입신고|전입신청', key):
        return False
    # Unknown qualifications, penalties and combined services need the full search tools.
    remainder = re.sub(
        r'안녕하세요|저기요|혹시|그럼|그러면|제가|이번에|새집으로|이사(?:를)?(?:했는데요?|했어요|했어|왔는데요?|왔어요|가는데|하고|후|했을때)?|'
        r'전입신고|전입신청|정부24|인터넷|온라인|직접|방문|주민센터|방법|절차|준비물|신분증|수수료|비용|기한|'
        r'어떻게|어디에서|어디서|어디로|언제까지|며칠|얼마|가능한가요|가능해요|가능해|가능|해야|되나요|돼요|'
        r'하면|신청|하는지|하는|하나요|해요|하죠|해줘|해|할수있나요|알려주세요|알려줘|궁금해요|'
        r'으로|에서|은|는|을|를|가|이|도|로|요|과|와', '', key)
    return not remainder


def paperless(text: str) -> bool:
    key = compact(text)
    return bool(re.search(r'전자증명서|문서지갑|전자지갑|전자제출|프린터|인쇄없이|출력없이|종이없이|종이대신|종이사용', key)
                or re.search(r'(?:인쇄|출력)(?:을)?(?:하지않|안하|안해|없이)|(?:안|못)(?:뽑|인쇄|출력)', key)
                or re.search(r'(휴대폰|핸드폰|전자|모바일|스마트폰|온라인|인터넷).{0,16}(보내|보낼|제출|전송|낼수|내도)', key))


def electronic_submission(text: str) -> bool:
    """Only use wallet guidance alone for the named certificates it actually lists."""
    key = compact(text)
    if not paperless(key) or not re.search(r'등본|초본|가족관계증명서|전자증명서|전자문서지갑', key):
        return False
    if not re.search(r'보내|보낼|제출|전송|낼수|내도|내야|내려|내기|종이없이|출력없이|인쇄없이|'
                     r'전자증명서(?:로|를)?(?:발급|받)|전자문서지갑(?:에|으로)발급', key):
        return False
    if re.search(r'제적|등기|법인|토지|임야|농지|건축|대장|호적|수수료|비용|발급기한|유효기간|대리|'
                 r'법적|근거|효력|거부|인증|비밀번호|오류|설치|pdf|캡처|스캔|보관기간|만료|해지', key):
        return False
    rest = re.sub(r'(?:주민등록표?)?(?:등본|초본)|가족관계증명서|전자증명서|전자문서지갑|정부24|'
                  r'전자제출|제출|발급|신청|서류|문서지갑|전자지갑', '', key)
    return not _CIVIC.search(rest)


def short_title(value) -> str:
    if not isinstance(value, str):
        return ''
    value = ' '.join(value.split())
    if not re.fullmatch(r'[\w ·ㆍ()-]{2,28}', value) or re.search(r'(?:\d[ -]?){6}', value):
        return ''
    if not safe_output(value, asking=True) or len(compact(value)) < 2:
        return ''
    return value


def alternatives(text: str) -> bool:
    """A request for more choices is distinct from asking to revisit a past answer."""
    key = compact(text)
    if re.search(r'(?:다시|한번더)(?:알려|보여|열어|확인|받|찾아)', key):
        return False
    return bool(re.search(r'다른|말고|제외|빼고|그밖|그외|외에|이외|나머지|더있|또있|또뭐|또어떤|또무슨', key))


def topic_key(title: str) -> str:
    """Compare labels, not whole answers. Remove institution prefixes and formatting variants."""
    label = title.rsplit(' · ', 1)[-1]
    key = compact(re.sub(r'\([^)]*\)', '', label))
    key = re.sub(r'표준|홈페이지|다운로드|양식|받기|안내|찾기|서식', '', key)
    key = key.replace('상가건물', '상가').replace('주민등록표', '주민등록')
    if '계약' in key and '상가' not in key:
        key = re.sub(r'(?:주택)?(?:전월세|전세|월세)(?:임대차)?', '주택임대차', key)
    return key


def already_covered(option: str, topics) -> bool:
    label = topic_key(option)
    for topic in topics:
        prev = topic_key(topic)
        if len(prev) >= 4 and (prev in label or len(label) >= 5 and label in prev):
            return True
    return False


def needs_context(text: str) -> bool:
    """Unspecified categories get a model decision before any expensive search."""
    key = compact(text)
    categories = re.fullmatch(
        r'(?:어떤|무슨|어떠한|여기서|여기는|혹시)?(?:증명서|민원|서류)(?:들)?(?:종류)?(?:가|이|는|은|로)?'
        r'(?:(?:뭐|어떤거|뭐뭐|무엇)(?:가|이)?|어떤게)?'
        r'(?:있(?:어|을까|지|나)?|가능(?:해|한가|할까)?|되나|돼|되는지|뭐야)(?:요)?',
        key)
    return (alternatives(text) or bool(categories) or bool(re.fullmatch(
        r'(?:안녕(?:하세요)?|저기요)?여권(?:이?요|은요|문의)?', key)) or bool(re.fullmatch(
        r'(?:안녕(?:하세요)?|저기요)?(?:민원|서류|증명서|등본|초본|신고|신청|지원금|발급|대리인)(?:을|를|이)?'
        r'(?:이요|요|필요해요|받고싶어요|떼려고요|발급받고싶어요|해주세요|하고싶어(?:요)?)?', key)))
