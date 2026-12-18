"""Share only the pinned XLM-R Unigram model between active ONNX encoders.

Both tokenizer.json files must pass the caller's integrity check first. The
tokenizers 0.22.1 canonical configurations differ in normalization and the mask
token's left-whitespace behavior. Each consumer owns its own tokenizer settings.
"""
from __future__ import annotations

from pathlib import Path
from threading import Lock
from weakref import WeakSet


_E5 = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
_BGE = "8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3"
_live = WeakSet()
_lock = Lock()


def _from_shared_model(base, digest):
    from tokenizers import AddedToken, Regex, Tokenizer, normalizers

    # Tokenizer(model) shares the Rust allocation, not padding or truncation.
    result = Tokenizer(base.model)
    result.pre_tokenizer = base.pre_tokenizer
    result.post_processor = base.post_processor
    result.decoder = base.decoder
    rules = [base.normalizer[0]]  # identical precompiled normalization table
    if digest == _BGE:
        rules.append(normalizers.Strip(left=False, right=True))
    rules.append(normalizers.Replace(Regex(" {2,}"), "▁" if digest == _BGE else " "))
    result.normalizer = normalizers.Sequence(rules)
    added = base.get_added_tokens_decoder()
    added[base.token_to_id("<mask>")] = AddedToken(
        "<mask>", special=True, normalized=False, lstrip=digest == _BGE,
    )
    result.add_special_tokens(list(added.values()))
    return result


class WebTokenizer:
    """Keep the shared vocabulary alive only as long as an encoder owns it."""

    def __init__(self, path: Path, verified_sha256: str):
        from tokenizers import Tokenizer

        # A model revision must pass a fresh parity check before joining the pool.
        if verified_sha256 not in (_E5, _BGE):
            self.tokenizer = Tokenizer.from_file(str(path))
            return
        with _lock:
            source = next(iter(_live), None)
            if source is None:
                self.tokenizer = Tokenizer.from_file(str(path))
            else:
                self.tokenizer = _from_shared_model(source.tokenizer, verified_sha256)
            _live.add(self)
