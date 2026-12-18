"""Process-local team invitation with opt-in, per-user OS credential storage."""
from __future__ import annotations

from contextlib import ExitStack
import ctypes as ct
import os
import sys
from threading import Lock

from . import web_llm

_SERVICE = 'Civic-Link.team-invite.v1'
_ACCOUNT = 'team'
_INVALID = '팀에서 받은 이용 코드를 확인해 주세요.'


def _windows(action: str, code: bytes) -> bytes | None:
    from ctypes import wintypes as w

    class Credential(ct.Structure):
        _fields_ = [
            ('Flags', w.DWORD), ('Type', w.DWORD), ('TargetName', w.LPWSTR),
            ('Comment', w.LPWSTR), ('LastWritten', w.FILETIME),
            ('CredentialBlobSize', w.DWORD), ('CredentialBlob', ct.c_void_p),
            ('Persist', w.DWORD), ('AttributeCount', w.DWORD), ('Attributes', ct.c_void_p),
            ('TargetAlias', w.LPWSTR), ('UserName', w.LPWSTR),
        ]

    api = ct.WinDLL('advapi32', use_last_error=True)
    ptr = ct.POINTER(Credential)
    api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ct.POINTER(ptr)]
    api.CredFree.argtypes = [ct.c_void_p]
    api.CredFree.restype = None
    api.CredWriteW.argtypes = [ptr, w.DWORD]
    api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    generic, local_machine, not_found = 1, 2, 1168
    if action == 'read':
        item = ptr()
        if api.CredReadW(_SERVICE, generic, 0, ct.byref(item)):
            try:
                return ct.string_at(item.contents.CredentialBlob, item.contents.CredentialBlobSize)
            finally:
                api.CredFree(item)
    elif action == 'delete':
        if api.CredDeleteW(_SERVICE, generic, 0):
            return None
    else:
        blob = ct.create_string_buffer(code)
        item = Credential(Type=generic, TargetName=_SERVICE, UserName=_ACCOUNT,
                          CredentialBlobSize=len(code), CredentialBlob=ct.addressof(blob),
                          Persist=local_machine)
        if api.CredWriteW(ct.byref(item), 0):
            return None
    if action == 'write' or ct.get_last_error() != not_found:
        raise OSError
    return None


def _macos(action: str, code: bytes) -> bytes | None:
    cf = ct.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    sec = ct.CDLL('/System/Library/Frameworks/Security.framework/Security')
    ptr, size = ct.c_void_p, ct.c_long

    def bind(fn, result, *args):
        fn.argtypes, fn.restype = args, result
        return fn

    release = bind(cf.CFRelease, None, ptr)
    create = bind(cf.CFDictionaryCreateMutable, ptr, ptr, size, ptr, ptr)
    put = bind(cf.CFDictionarySetValue, None, ptr, ptr, ptr)
    string = bind(cf.CFStringCreateWithCString, ptr, ptr, ct.c_char_p, ct.c_uint32)
    data = bind(cf.CFDataCreate, ptr, ptr, ct.c_char_p, size)
    add = bind(sec.SecItemAdd, ct.c_int32, ptr, ptr)
    update = bind(sec.SecItemUpdate, ct.c_int32, ptr, ptr)
    delete = bind(sec.SecItemDelete, ct.c_int32, ptr)
    read = bind(sec.SecItemCopyMatching, ct.c_int32, ptr, ct.POINTER(ptr))
    not_found = -25300

    # Dictionaries use raw pointers. Keep all owned objects alive until the API returns.
    with ExitStack() as cleanup:
        def own(value):
            if not value:
                raise OSError
            cleanup.callback(release, value)
            return value

        def attribute(name):
            return ptr.in_dll(sec, name)

        query = own(create(None, 0, None, None))
        put(query, attribute('kSecClass'), attribute('kSecClassGenericPassword'))
        for key, value in [('kSecAttrService', _SERVICE), ('kSecAttrAccount', _ACCOUNT)]:
            put(query, attribute(key), own(string(None, value.encode(), 0x08000100)))
        if action == 'read':
            put(query, attribute('kSecReturnData'), ptr.in_dll(cf, 'kCFBooleanTrue'))
            result = ptr()
            status = read(query, ct.byref(result))
            if status == 0:
                own(result)
                length = bind(cf.CFDataGetLength, size, ptr)(result)
                source = bind(cf.CFDataGetBytePtr, ptr, ptr)(result)
                return ct.string_at(source, length)
        elif action == 'delete':
            status = delete(query)
        else:
            value = own(data(None, code, len(code)))
            changes = own(create(None, 0, None, None))
            put(changes, attribute('kSecValueData'), value)
            status = update(query, changes)
            if status == not_found:
                put(query, attribute('kSecValueData'), value)
                status = add(query, None)
        if status and (action == 'write' or status != not_found):
            raise OSError
    return None


def _vault(action: str, code: str = '') -> str | None:
    try:
        if sys.platform == 'darwin':
            result = _macos(action, code.encode('ascii'))
        elif sys.platform == 'win32':
            result = _windows(action, code.encode('ascii'))
        else:
            raise OSError
        return result.decode('ascii') if result is not None else None
    except (OSError, AttributeError, ValueError, ct.ArgumentError):
        if action == 'delete':
            message = '저장한 코드를 삭제할 수 없습니다. 기기의 자격 증명 저장소를 확인해 주세요.'
        else:
            message = '기기에 코드를 저장할 수 없습니다. 저장 선택을 해제하고 다시 시도해 주세요.'
        raise web_llm.RelayConfigError(message) from None


class TeamAccess:
    """Connected means a code is configured. Only the relay verifies its validity."""

    def __init__(self, team_url: str | None = None):
        self._lock = Lock()
        self._require_code = os.getenv('CIVIC_REQUIRE_TEAM_CODE') == '1'
        self._team_url = web_llm.validate_relay_url(team_url) if team_url is not None else None
        self._credentials = None
        self._remembered = False
        self._url = os.getenv('CIVIC_RELAY_URL')
        self._token = os.getenv('CIVIC_TEAM_TOKEN')
        if self._team_url and self._url is not None and self._url != self._team_url:
            raise web_llm.RelayConfigError('설정된 팀과 배포본이 일치하지 않습니다.')
        if self._token is None:
            try:
                saved = _vault('read')
                if saved:
                    self._credentials = self._parse(saved)
                    self._remembered = True
            except web_llm.ModelError:
                # A locked/unavailable vault or a stale code must not block session-only use.
                pass

    def _parse(self, code):
        if not isinstance(code, str) or code.count('.') != 1:
            raise web_llm.RelayAuthError(_INVALID)
        ref, token = code.split('.')
        try:
            url = web_llm.validate_relay_url(f'https://{ref}.supabase.co/functions/v1/civic-answer')
            web_llm.validate_team_token(token)
        except web_llm.ModelError:
            raise web_llm.RelayAuthError(_INVALID) from None
        if self._team_url is not None and url != self._team_url:
            raise web_llm.RelayConfigError('이 앱을 배포한 팀의 이용 코드를 입력해 주세요.')
        if self._url is not None and url != web_llm.validate_relay_url(self._url):
            raise web_llm.RelayConfigError('설정된 팀과 이용 코드가 일치하지 않습니다.')
        return url, token

    def activate(self, code: str, remember: bool = False) -> None:
        credentials = self._parse(code)
        with self._lock:
            if remember is True:
                if self._token is not None:
                    raise web_llm.RelayConfigError('기기에 지정된 코드가 있어 저장할 수 없습니다. 저장 선택을 해제해 주세요.')
                _vault('write', code)
            elif self._remembered:
                _vault('delete')
            self._credentials = credentials
            self._remembered = remember is True

    def clear(self) -> None:
        with self._lock:
            if self._remembered:
                _vault('delete')
            self._credentials = None
            self._remembered = False

    def status(self) -> dict:
        with self._lock:
            connected = self._credentials is not None
            if not connected and self._token is not None:
                try:
                    web_llm.validate_relay_url(self._url)
                    web_llm.validate_team_token(self._token)
                    connected = True
                except web_llm.ModelError:
                    pass
            status = {'connected': connected, 'remembered': self._remembered}
            if self._require_code:
                status['required'] = True
            return status

    def client(self, schema=None):
        with self._lock:
            url, token = self._credentials or (self._url, self._token)
        # Do not even probe the development model port from a distributed app.
        if self._require_code and not token:
            raise web_llm.RelayAuthError('팀에서 받은 이용 코드를 입력하면 대화를 시작할 수 있어요.')
        return web_llm.make_client(schema=schema, team_token=token, relay_url=url)
