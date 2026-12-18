"""A portable inverted index for the packaged corpus and NumPy BM25 scoring."""
from __future__ import annotations

from collections import defaultdict
import json
import math

import numpy as np


class BM25Index:
    """One contiguous range of (chunk position, frequency) pairs per term."""

    def __init__(self, size, tokens, offsets, positions, frequencies):
        if (not isinstance(tokens, list) or not all(isinstance(k, str) and k for k in tokens)
                or len(set(tokens)) != len(tokens)
                or any(a.ndim != 1 or a.dtype != '<i4' for a in (offsets, positions, frequencies))
                or len(offsets) != len(tokens) + 1 or offsets[0] != 0
                or offsets[-1] != len(positions) or np.any(offsets[1:] <= offsets[:-1])
                or len(positions) != len(frequencies) or np.any(frequencies <= 0)
                or np.any(positions < 0) or np.any(positions >= size)):
            raise ValueError('Invalid BM25 postings')
        # A repeated position in one term would make indexed addition ambiguous.
        unordered = positions[1:] <= positions[:-1]
        unordered[offsets[1:-1] - 1] = False
        if np.any(unordered):
            raise ValueError('BM25 positions must be unique and increasing per term')
        self.terms = {token: i for i, token in enumerate(tokens)}
        self.offsets, self.positions, self.frequencies = offsets, positions, frequencies
        self.lengths = np.bincount(positions, weights=frequencies, minlength=size)
        self.average = max(float(self.lengths.mean()), 1.)

    @classmethod
    def build(cls, size, counts):
        postings = defaultdict(list)
        for position, row in enumerate(counts):
            for token, frequency in row.items():
                postings[token].append((position, frequency))
        offsets, positions, frequencies = [0], [], []
        for entries in postings.values():
            for position, frequency in entries:
                positions.append(position)
                frequencies.append(frequency)
            offsets.append(len(positions))
        return cls(size, list(postings), *(np.asarray(a, dtype='<i4') for a in (offsets, positions, frequencies)))

    def save(self, path, fingerprint, tokenizer):
        tokens = json.dumps(list(self.terms), ensure_ascii=False, separators=(',', ':')).encode()
        with path.open('xb') as output:
            np.savez(output, version=np.int64(1), fingerprint=fingerprint, tokenizer=tokenizer,
                     tokens=np.frombuffer(tokens, dtype=np.uint8), offsets=self.offsets,
                     positions=self.positions, frequencies=self.frequencies)

    @classmethod
    def load(cls, path, size, fingerprint, tokenizer):
        with np.load(path, allow_pickle=False) as data:
            if (set(data.files) != {'version', 'fingerprint', 'tokenizer', 'tokens', 'offsets',
                                    'positions', 'frequencies'}
                    or data['version'].item() != 1 or data['fingerprint'].item() != fingerprint
                    or data['tokenizer'].item() != tokenizer):
                raise ValueError('BM25 corpus or tokenizer mismatch')
            tokens = json.loads(data['tokens'].tobytes())
            return cls(size, tokens, data['offsets'], data['positions'], data['frequencies'])

    def score(self, tokens, config):
        k1, b = config.bm25_k1, config.bm25_b
        scores = np.zeros(len(self.lengths), dtype=float)
        # Match the scalar implementation's term order and floating-point operations.
        for token in sorted(set(tokens)):
            index = self.terms.get(token)
            if index is None:
                continue
            start, stop = self.offsets[index:index + 2]
            positions = self.positions[start:stop]
            frequencies = self.frequencies[start:stop]
            count = len(positions)
            idf = math.log(1 + (len(scores) - count + .5) / (count + .5))
            denominator = frequencies + k1 * (1 - b + b * self.lengths[positions] / self.average)
            scores[positions] += idf * frequencies * (k1 + 1) / denominator
        return scores
