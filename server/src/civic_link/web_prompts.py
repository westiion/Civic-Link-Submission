"""The distributed client selects a protocol mode. Only the server supplies instructions."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def _development_prompts():
    # Development only. The deployment prompts are deliberately absent from the app bundles.
    path = Path(__file__).resolve().parents[2] / 'supabase/functions/civic-answer/prompts.json'
    return json.loads(path.read_text(encoding='utf-8'))


def messages(client, mode: str, data: dict) -> list[dict]:
    if mode not in ('civic', 'dialogue', 'route'):
        raise ValueError('unknown conversation mode')
    system = f'{mode}/4'
    if getattr(client, 'model', 'relay') != 'relay':
        source = _development_prompts()
        system = '\n'.join([*source['common'], *source[mode]])
    return [{'role': 'system', 'content': system},
            {'role': 'user', 'content': json.dumps(data, ensure_ascii=False, separators=(',', ':'))}]
