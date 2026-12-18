"""Clarification, masking and response checks for the chat client."""
import re

DEFAULT_TTL_SECONDS = 300
NOTICE = '주민등록번호·전화번호·카드번호 등 개인정보는 입력하지 마세요. 답변은 한 번만 받을 수 있습니다.'
MASK = '[개인정보 삭제]'


_PERSONAL_PATTERNS = (
    re.compile(r'(?<!\d)\d{6}[-\s]?[1-8]\d{6}(?!\d)'),                      # 주민·외국인등록번호
    re.compile(r'(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),       # 휴대전화
    re.compile(r'(?<!\d)0\d{1,2}[-.\s]\d{3,4}[-.\s]\d{4}(?!\d)'),           # 일반전화
    re.compile(r'(?<!\d)(?:\d{4}[-\s]?){3}\d{4}(?!\d)'),                    # 카드번호(16자리)
)
_ASKS_FOR_IDENTIFIER = re.compile(r'주민\s*(?:등록)?\s*번호|외국인\s*등록\s*번호|카드\s*번호|계좌\s*번호|비밀번호|인증\s*번호|OTP')
_UNKNOWN_REPLY = re.compile(r'모르겠|모릅니다|몰라|모르는|잘\s*모|기억(?:이)?\s*(?:안|나지)|알\s*수\s*없|알지\s*못')
_SHORT_REPLY = 15


def question_violations(question):
    """Reasons a generated question must not be shown to the user (empty list = fine)."""
    return ['asks_for_personal_identifier'] if _ASKS_FOR_IDENTIFIER.search(question) else []


def mask_personal(text):
    """Replace identifiers typed by the user; returns (masked text, number of replacements)."""
    count = 0
    for pattern in _PERSONAL_PATTERNS:
        text, n = pattern.subn(MASK, text)
        count += n
    return text, count


def is_unknown_reply(text):
    """A short reply that only says the user does not know. Longer replies may still carry facts."""
    stripped = text.strip()
    return bool(stripped) and len(stripped) <= _SHORT_REPLY and bool(_UNKNOWN_REPLY.search(stripped))


def needs_information_text(question):
    return ('알려 주신 내용만으로는 정확히 안내드리기 어렵습니다. 아래 내용을 확인하신 뒤 다시 문의해 주세요.\n\n'
            f'- {question}')
