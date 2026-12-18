"""Offline INT8 BGE v2-m3 cross-encoder. No PyTorch or Transformers required."""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import platform

import numpy as np

# Fixed ONNX graph and its external tensor data produced by prepare_web_reranker.py.
ARTIFACTS = {
    "model_quantized.onnx": "c73c716042397b78f31fbb646662b1f11d0693d3e04f27886772a86652d5f66d",
    "model_quantized.data": "56017ba05cda7778d061037592f4cf91d01760d0d69c536574fca956aeee4a16",
    "tokenizer.json": "8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3",
}


def verify_file(path: Path, expected: str) -> None:
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            raise ValueError(f"재정렬 파일이 손상되었거나 버전이 다릅니다. {path.name}")


def _thread_count(requested: int | None) -> int:
    cores = os.cpu_count() or 1
    if requested is not None:
        if type(requested) is not int or requested < 1:
            raise ValueError("invalid reranker thread count")
        return min(requested, cores)
    # Leave cores for the browser and OS. Saturating all cores increased tail
    # latency on Apple Silicon. Keep the portable cap on CPUs with SMT.
    if platform.system() == "Darwin" and platform.machine() == "arm64" and cores >= 12:
        return min(16, cores - 2)
    return min(4, cores)


class CompactReranker:
    """Share one CPU session across queries, preserving one logit per passage."""

    def __init__(self, model_path: Path, *, max_length: int = 512, threads: int | None = None):
        if type(max_length) is not int or not 8 <= max_length <= 8192:
            raise ValueError("invalid reranker token limit")
        thread_count = _thread_count(threads)
        model_path = Path(model_path)
        for name, digest in ARTIFACTS.items():
            verify_file(model_path / name, digest)

        import onnxruntime as ort
        from .web_tokenizer import WebTokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = thread_count
        options.inter_op_num_threads = 1
        # Avoid repeated worker wakeups between transformer operations, but
        # stop spinning as soon as each Run finishes (including network waits).
        options.add_session_config_entry("session.intra_op.allow_spinning", "1")
        options.add_session_config_entry("session.force_spinning_stop", "1")
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        # Pass the graph path, not a bytes object, to preserve external data loading.
        self._session = ort.InferenceSession(
            str(model_path / "model_quantized.onnx"),
            sess_options=options, providers=["CPUExecutionProvider"],
        )
        self._vocabulary = WebTokenizer(model_path / "tokenizer.json", ARTIFACTS["tokenizer.json"])
        self._tokenizer = self._vocabulary.tokenizer
        self._tokenizer.no_truncation()
        self._token_budget = max_length - self._tokenizer.num_special_tokens_to_add(True)

    def score(self, query: str, passages: list[str]) -> list[float]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("empty reranker query")
        question = self._tokenizer.encode(query, add_special_tokens=False)
        remaining = self._token_budget - len(question)
        if remaining < 1:
            raise ValueError("query exceeds the configured reranker input limit")
        # Single pairs avoid padding, bound peak RAM and keep dynamic quantization
        # independent of other candidates, even if candidate count changes.
        scores = []
        for passage in passages:
            if not isinstance(passage, str) or not passage.strip():
                raise ValueError("empty reranker passage")
            document = self._tokenizer.encode(passage, add_special_tokens=False)
            if len(document) > remaining:
                document.truncate(remaining)
            pair = self._tokenizer.post_process(question, document)
            logits, = self._session.run(["logits"], {
                "input_ids": np.asarray([pair.ids], dtype=np.int64),
                "attention_mask": np.asarray([pair.attention_mask], dtype=np.int64),
            })
            if logits.shape != (1, 1) or not math.isfinite(logits[0, 0]):
                raise ValueError("reranker returned invalid relevance scores")
            scores.append(float(logits[0, 0]))
        return scores
