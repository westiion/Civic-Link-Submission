"""Pause and resume one clarification using the local session store."""
from __future__ import annotations

from .clarify import MASK, NOTICE, is_unknown_reply, mask_personal, needs_information_text
from .controller import RetrievalAgent
from .session import SessionStore

_SETS = ('seen_ids', 'supplied_ids')


def _dehydrate(state):
    out = dict(state)
    for name in _SETS:
        out[name] = sorted(out[name])
    return out


def _hydrate(stored):
    state = dict(stored)
    for name in _SETS:
        state[name] = set(state[name])
    return state


class InteractiveAgent(RetrievalAgent):
    def __init__(self, client, tools, *, store: SessionStore, **kwargs):
        super().__init__(client, tools, **kwargs)
        self.store = store

    def _pause(self, state, question, source='model'):
        state['pending'] = {'question': question, 'source': source}
        state['events'].append({'stage': 'paused', 'question': question, 'source': source})
        expires = self.store.put_waiting(state['session_id'], _dehydrate(state), question)
        return {'status': 'waiting_for_user', 'session_id': state['session_id'], 'question': question,
                'message': f'{question}\n\n({NOTICE})', 'expires_at': expires,
                'model_calls': state['model_calls'], 'tool_calls': state['tool_calls'],
                'events': state['events']}

    def start(self, question, *, session_id):
        masked, count = mask_personal(question)
        state = self._state(masked)
        state['session_id'] = session_id
        if count:
            state['events'].append({'stage': 'personal_info_masked', 'where': 'question', 'count': count})
        self.store.purge_expired()
        state['ask_allowed'] = True
        return self._loop(state)

    def reply(self, session_id, text):
        """Continue a paused run with the user's one answer. Raises a SessionError subclass if it cannot."""
        state = _hydrate(self.store.claim(session_id))
        try:
            question = state.pop('pending')['question']
            masked, count = mask_personal(text)
            state['ask_allowed'] = False
            state.setdefault('clarifications', []).append(
                {'assistant_clarification': question, 'user_reply': masked})
            state['events'].append({'stage': 'clarification', 'question': question, 'reply': masked,
                                    'personal_info_masked': count})
            if is_unknown_reply(masked) or not masked.replace(MASK, '').strip():
                result = self._finish(state, 'needs_information', needs_information_text(question))
            else:
                query = f"{state['question']} {masked}"
                state['events'].append({'stage': 'follow_up_search', 'query': query})
                if state['tool_calls'] < self.config.max_tool_calls:
                    self._execute(state, 'search', {'query': query})
                result = self._loop(state)
        except BaseException:
            self.store.release(session_id)
            raise
        self.store.finish(session_id)
        return result
