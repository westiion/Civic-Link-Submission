"""Offline CPU encoder matching the multilingual E5 retrieval training format."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import os
from pathlib import Path
from threading import Lock

import numpy as np

from .agent.index import normalized_vectors


REPOSITORY = "Xenova/multilingual-e5-small"
REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
# The original INT8 weights are stored in ONNX external data format. Changing
# the storage layout preserves the tokenizer, encoder fingerprint and index.
ARTIFACTS = {
    "model_quantized.onnx": "021e3cf8b4e173b4da046344a059a80afe3217bfb57f7e6dd4a427bc39857a85",
    "model_quantized.data": "6806b19fcb5aa552bfcc86ba3db9424c76997001c611db9f3e235746db599906",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
}
MAX_TOKENS = 512
DIMENSION = 384


@lru_cache(maxsize=8)
def _digest(path: Path, size: int, modified_ns: int) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_model(directory: Path) -> None:
    for name, expected in ARTIFACTS.items():
        file = directory / name
        stat = file.stat()
        if _digest(file.resolve(), stat.st_size, stat.st_mtime_ns) != expected:
            raise ValueError(f"임베딩 모델 파일이 손상되었거나 버전이 다릅니다. {file.name}")


def _pool(hidden: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Exclude padding from both the sum and denominator; return L2 unit rows."""
    if hidden.ndim != 3 or hidden.shape[:2] != mask.shape:
        raise ValueError("unexpected embedding shape")
    counts = mask.sum(axis=1, keepdims=True, dtype=np.float32)
    if np.any(counts <= 0):
        raise ValueError("empty embedding attention mask")
    sums = np.sum(hidden, axis=1, where=mask[:, :, None].astype(bool), dtype=np.float32)
    return normalized_vectors(sums / counts, rows=len(mask))


class LocalEmbedder:
    model = REPOSITORY

    def __init__(self, model_path: Path):
        self.model_path = Path(model_path)
        self._lock = Lock()
        self._session = None

    @property
    def fingerprint(self) -> str:
        verify_model(self.model_path)
        spec = f"{self.model}@{REVISION}:query: /passage: /{MAX_TOKENS}/masked-mean/l2"
        return hashlib.sha256(spec.encode()).hexdigest()

    def _load(self) -> None:
        if self._session is not None:
            return
        verify_model(self.model_path)
        import onnxruntime as ort
        from .web_tokenizer import WebTokenizer

        self._vocabulary = WebTokenizer(self.model_path / "tokenizer.json", ARTIFACTS["tokenizer.json"])
        tokenizer = self._vocabulary.tokenizer
        tokenizer.enable_truncation(max_length=MAX_TOKENS)
        tokenizer.enable_padding(pad_id=tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._tokenizer = tokenizer
        self._session = ort.InferenceSession(str(self.model_path / "model_quantized.onnx"),
                                             sess_options=options, providers=["CPUExecutionProvider"])

    def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        if not texts or any(not isinstance(x, str) or not x.strip() for x in texts):
            raise ValueError("embedding inputs must be non-empty strings")
        prefix = "query: " if query else "passage: "
        with self._lock:
            self._load()
            encoded = self._tokenizer.encode_batch([prefix + text for text in texts])
            mask = np.asarray([item.attention_mask for item in encoded], dtype=np.int64)
            inputs = {
                "attention_mask": mask,
                "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
                "token_type_ids": np.asarray([item.type_ids for item in encoded], dtype=np.int64),
            }
            hidden, = self._session.run(["last_hidden_state"], inputs)
            pooled = _pool(hidden, mask)
            if pooled.shape != (len(texts), DIMENSION):
                raise ValueError("unexpected embedding dimension")
            return pooled.tolist()
