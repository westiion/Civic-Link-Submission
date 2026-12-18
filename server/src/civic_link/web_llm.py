"""Send only the agent's generation prompt to the team relay, or use a loopback dev server."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from http.client import HTTPException
import json
import os
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .agent.clarify import MASK, mask_personal
from .agent.client import ModelError
from .agent.protocol import _unique_object

_LOCAL_URL = 'http://127.0.0.1:1234/v1/chat/completions'
_RELAY = re.compile(r'https://[a-z0-9]{20}\.supabase\.co/functions/v1/civic-answer')
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43,128}')
_CONFIG_ERROR = '상담 연결 설정을 확인해 주세요.'
_AUTH_ERROR = '팀 이용 코드를 확인하거나 새 코드를 받아 주세요.'
_RESPONSE_ERROR = '답변을 받지 못했습니다. 잠시 후 다시 시도해 주세요.'
_NDJSON = 'application/x-ndjson'
_MAX_BYTES = 1024 * 1024
_SENSITIVE = re.compile(
    r'(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w+|(?<!\d)(?:\d[- ]?){9,18}\d(?!\d)'
    r'|[A-Za-z0-9_-]{43,}|(?:sk-|AIza|ghp_|github_pat_)[A-Za-z0-9_-]{8,}'
    r'|(?:Bearer\s+|(?:api[_ -]?key|password|비밀번호|인증번호|token)\s*[:=]\s*)[^\s,;]+',
    re.IGNORECASE,
)


class RelayConfigError(ModelError):
    """Operator configuration needs attention."""


class RelayAuthError(ModelError):
    """The team credential is missing, invalid or expired."""


class RelayQuotaError(ModelError):
    """The member's request allowance was exhausted."""


class RelayUnavailable(ModelError):
    """The relay has not been activated or is temporarily unavailable."""


class RelayFormatError(ModelError):
    """The reply was structurally invalid. Only the bounded civic loop may retry it."""


class RelayConnectionError(ModelError):
    """No usable response arrived over the network."""


class RelayBusyError(ModelError):
    """The generation service has limited concurrent use."""


class RelayBlockedError(ModelError):
    """The reply cannot be displayed. Its content must never be forwarded."""


def _failure(reason):
    issue = {'format': RelayFormatError, 'busy': RelayBusyError, 'blocked': RelayBlockedError,
             'timeout': RelayConnectionError, 'unavailable': RelayConnectionError}.get(reason, ModelError)
    return issue(_RESPONSE_ERROR)


def _read_stream(response, token, limit, on_preview):
    """Only the final decision can complete a call. Never promote a truncated preview."""
    remaining = _MAX_BYTES
    prefix = ''
    while remaining:
        bound = min(remaining, 256 * 1024)
        line = response.readline(bound + 1)
        if len(line) > bound or not line.endswith(b'\n'):
            raise RelayConnectionError(_RESPONSE_ERROR)
        remaining -= len(line)
        packet = json.loads(line.decode('utf-8'), object_pairs_hook=_unique_object)
        if not isinstance(packet, dict):
            raise ModelError(_RESPONSE_ERROR)
        kind = packet.get('type')
        if kind == 'error' and set(packet) == {'type', 'reason'}:
            raise _failure(packet['reason'])
        text = packet.get('text')
        if set(packet) != {'type', 'text'} or not isinstance(text, str) or not text:
            raise ModelError(_RESPONSE_ERROR)
        # JSON can contain escaped lone surrogates even if the wire bytes are UTF-8.
        text.encode('utf-8')
        if kind == 'delta':
            prefix += text
            if len(prefix) > limit or token in prefix:
                raise RelayBlockedError(_RESPONSE_ERROR)
            on_preview(prefix)
            continue
        if kind != 'result' or response.read(1):
            raise ModelError(_RESPONSE_ERROR)
        if prefix:
            final = json.loads(text, object_pairs_hook=_unique_object)
            if (not isinstance(final, dict) or 'scope' in final or final.get('action') != 'respond'
                    or not isinstance(final.get('arguments'), dict)
                    or not isinstance(final['arguments'].get('text'), str)
                    or not final['arguments']['text'].startswith(prefix)):
                raise RelayBlockedError(_RESPONSE_ERROR)
        return {'text': text}
    raise RelayConnectionError(_RESPONSE_ERROR)


def validate_relay_url(value: str | None) -> str:
    if not isinstance(value, str) or not _RELAY.fullmatch(value):
        raise RelayConfigError(_CONFIG_ERROR)
    return value


def validate_team_token(value: str | None) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise RelayAuthError(_AUTH_ERROR)
    return value


def mask_input(text: str) -> str:
    """Best effort for structured identifiers. Apply to user input, not evidence IDs."""
    return _SENSITIVE.sub(MASK, mask_personal(text)[0])


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


_open = build_opener(ProxyHandler({}), _NoRedirect()).open


def _relay_payload(messages: list[dict]) -> dict:
    if not isinstance(messages, list) or len(messages) != 2:
        raise ModelError(_RESPONSE_ERROR)
    for row, role in zip(messages, ('system', 'user')):
        if (not isinstance(row, dict) or set(row) != {'role', 'content'} or row['role'] != role
                or not isinstance(row['content'], str) or not row['content'].strip()):
            raise ModelError(_RESPONSE_ERROR)
    if sum(len(row['content']) for row in messages) > 80_000:
        raise ModelError('대화가 너무 깁니다. 새 대화로 질문해 주세요.')
    return {'messages': messages}


@dataclass
class _ChatClient:
    endpoint: str
    _token: str = field(repr=False)
    model: str = 'civic-chat'
    max_tokens: int = 1400
    context_length: int = 16384
    schema: dict | None = None
    last_usage: dict | None = None
    last_error: ModelError | None = None

    def available(self) -> bool:
        """Never send a draft to an unrelated service that happens to use the dev port."""
        if self._token:
            return True
        try:
            endpoint = self.endpoint.removesuffix('/chat/completions') + '/models'
            with _open(Request(endpoint), timeout=1.2) as response:
                rows = json.loads(response.read(256 * 1024))['data']
            return any(row.get('id') == self.model for row in rows)
        except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return False

    def complete(self, messages: list[dict], *, on_preview: Callable[[str], None] | None = None) -> str:
        self.last_usage = self.last_error = None
        try:
            return self._send(messages, on_preview)
        except ModelError as exc:
            # The controller converts ModelError to a run result. Keep a safe copy
            # for callers that need to distinguish an expired code from a quota.
            self.last_error = type(exc)(str(exc))
            raise

    def _send(self, messages: list[dict], on_preview) -> str:
        stream = False
        if self._token:
            payload = _relay_payload(messages)
            mode = messages[0]['content']
            stream = on_preview is not None and mode in ('civic/4', 'dialogue/4', 'route/4')
        else:
            payload = {
                'model': self.model, 'messages': messages, 'stream': False, 'temperature': 0,
                'max_tokens': self.max_tokens, 'chat_template_kwargs': {'enable_thinking': False},
                'response_format': {'type': 'json_schema', 'json_schema': {
                    'name': 'decision', 'schema': self.schema or {'type': 'object', 'additionalProperties': True},
                }},
            }
        try:
            data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
            request = Request(self.endpoint, data, headers={'Content-Type': 'application/json'})
            if self._token:
                if self._token.encode() in data:
                    raise RelayAuthError(_AUTH_ERROR)
                request.add_unredirected_header('Authorization', f'Bearer {self._token}')
                if stream:
                    request.add_header('Accept', _NDJSON)
            with _open(request, timeout=90) as response:
                content_type = getattr(response, 'headers', {}).get('Content-Type', '')
                if stream and content_type.partition(';')[0].strip().lower() == _NDJSON:
                    result = _read_stream(response, self._token, 4500 if mode == 'civic/4' else 1200, on_preview)
                else:
                    # Older relays reply with one JSON object even when NDJSON was requested.
                    raw = response.read(_MAX_BYTES + 1)
                    if len(raw) > _MAX_BYTES:
                        raise ModelError(_RESPONSE_ERROR)
                    result = json.loads(raw)
            if self._token:
                if set(result) != {'text'}:
                    raise ModelError(_RESPONSE_ERROR)
                text = result['text']
            else:
                choice = result['choices'][0]
                if choice['finish_reason'] != 'stop':
                    raise ModelError(_RESPONSE_ERROR)
                text = choice['message']['content']
            if not isinstance(text, str) or not text.strip() or (self._token and self._token in text):
                raise ModelError(_RESPONSE_ERROR)
        except HTTPError as exc:
            failure = exc.headers.get('X-Civic-Failure') if exc.headers else None
            exc.close()
            if self._token and exc.code in (401, 403):
                raise RelayAuthError(_AUTH_ERROR) from None
            if self._token and exc.code == 429:
                raise RelayQuotaError('팀 이용 한도에 도달했습니다. 팀 담당자에게 문의해 주세요.') from None
            if self._token and exc.code == 503:
                raise RelayUnavailable('팀의 답변 서비스가 준비되지 않았어요. 팀 담당자에게 확인해 주세요.') from None
            if self._token and exc.code == 502:
                raise _failure(failure) from None
            raise ModelError(_RESPONSE_ERROR) from None
        except (OSError, HTTPException):
            raise RelayConnectionError(_RESPONSE_ERROR) from None
        except (ValueError, TypeError, KeyError, IndexError, RecursionError):
            raise ModelError(_RESPONSE_ERROR) from None
        if not self._token and isinstance(result.get('usage'), dict):
            self.last_usage = result['usage']
        return text.strip()


def make_client(schema: dict | None = None, team_token: str | None = None,
                relay_url: str | None = None) -> _ChatClient:
    """A partial or invalid relay configuration must never fall back to a local model."""
    if relay_url is None:
        relay_url = os.getenv('CIVIC_RELAY_URL')
    if team_token is None:
        team_token = os.getenv('CIVIC_TEAM_TOKEN')
    if relay_url is not None or team_token is not None:
        return _ChatClient(validate_relay_url(relay_url), validate_team_token(team_token),
                           model='relay', max_tokens=2048, context_length=80_000)

    endpoint = os.getenv('CIVIC_CHAT_ENDPOINT', _LOCAL_URL)
    local = re.fullmatch(r'http://(?:127\.0\.0\.1|localhost|\[::1\]):([1-9][0-9]{0,4})/v1/chat/completions',
                         endpoint)
    if not local or int(local[1]) > 65535:
        raise RelayConfigError(_CONFIG_ERROR)
    model = os.getenv('CIVIC_CHAT_MODEL', 'civic-chat').strip()
    try:
        max_tokens = int(os.getenv('CIVIC_MAX_TOKENS', '1400'))
        context = int(os.getenv('CIVIC_CONTEXT_LENGTH', '16384'))
    except ValueError:
        raise RelayConfigError(_CONFIG_ERROR) from None
    if not model or not 0 < max_tokens < context:
        raise RelayConfigError(_CONFIG_ERROR)
    return _ChatClient(endpoint, '', model, max_tokens, context, schema)
