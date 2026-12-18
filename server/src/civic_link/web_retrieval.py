"""Process-owned retrieval tools for the web agent. No user queries are cached."""
from __future__ import annotations

from collections import Counter
from functools import cached_property
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import tempfile
from threading import Lock
import unicodedata
from zipfile import BadZipFile

import numpy as np

from .agent.bm25 import BM25Index
from .agent.graph import GraphTool
from .agent.index import INDEX_VERSION, PASSAGE_FORMAT, DenseIndex, load_corpus
from .agent.search import HybridSearchTool, LocalBGEReranker, SearchConfig
from .common import ROOT


_BGE_FP32 = (ROOT / '.cache/reranker-models/models--BAAI--bge-reranker-v2-m3/snapshots'
             / '953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e')
_MODELS = ROOT / '.cache/web-models'
_LEXICON_VERSION = 'kiwi-content+surface-v1:0.24.1:'
_ARTICLE = re.compile(r'제\s*(\d+)\s*조(?:\s*의\s*(\d+))?')
_SURFACE = re.compile(r'[가-힣]{2,}|[a-z][a-z0-9_-]*|\d+')


def _bm25_key(text, version=_LEXICON_VERSION):
    return hashlib.sha256((version + text).encode()).hexdigest()


def _lexicon_tokenizer(postings):
    """Reuse exact article/surface terms and split Korean words by longest corpus morph."""
    sizes = sorted({len(token) - 2 for token in postings if token.startswith('m:') and len(token) > 3},
                   reverse=True)

    def tokenize(text):
        value = unicodedata.normalize('NFC', text).lower()
        tokens = ['l:제' + m[1] + '조' + ('의' + m[2] if m[2] else '') for m in _ARTICLE.finditer(value)]
        for term in _SURFACE.findall(value):
            tokens.append('s:' + term)
            if term.isascii():
                tokens.append('m:' + term)
                continue
            offset = 0
            while offset < len(term):
                for n in sizes:
                    if offset + n <= len(term) and 'm:' + term[offset:offset+n] in postings:
                        tokens.append('m:' + term[offset:offset+n])
                        offset += n
                        break
                else:
                    offset += 1
        return tokens

    return tokenize


def _device():
    requested = os.getenv('BGE_DEVICE', 'auto').lower()
    if requested not in ('mps', 'auto'):
        return requested
    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        import torch
        if torch.backends.mps.is_available():
            return 'mps'
    if requested == 'mps':
        raise ValueError('이 기기에서는 BGE에 MPS를 사용할 수 없습니다.')
    return 'cpu'


def _publish_counts(path, counts):
    # Concurrent launches can each publish a complete index, never a partial file.
    temporary = None
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False,
                                         encoding='utf-8') as stream:
            temporary = Path(stream.name)
            json.dump(counts, stream, ensure_ascii=False, separators=(',', ':'))
        temporary.replace(path)
    except OSError:
        # Read-only deployments can still run an ordinary in-memory BM25 index.
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _bm25_path(index_path):
    packed = index_path.with_suffix('.bm25.npz')
    legacy = index_path.with_suffix('.bm25.json')
    return legacy if not packed.exists() and legacy.is_file() else packed


class _WebSearch(HybridSearchTool):
    def _prepare(self):
        """Open the shipped postings directly. Keep older per-document caches readable."""
        if self._chunks is not None:
            return
        mode = os.getenv('CIVIC_TOKENIZER', 'lexicon')
        if mode == 'kiwi':
            from kiwipiepy import __version__ as kiwi_version
            from .tokenization import TOKENIZER_NAME, tokenize
            version = f'{TOKENIZER_NAME}:{kiwi_version}:'
        elif mode == 'lexicon':
            version = _LEXICON_VERSION
            path = _bm25_path(self.index_path)
            if path.suffix == '.npz':
                chunks = load_corpus(self.db_path)
                index = DenseIndex.load(self.index_path, chunks, self.embedder)
                try:
                    bm25 = BM25Index.load(path, len(chunks), index.metadata['corpus_fingerprint'], version)
                except (BadZipFile, KeyError, TypeError, ValueError, EOFError) as exc:
                    raise ValueError('BM25 색인이 손상되었거나 코퍼스와 일치하지 않습니다.') from exc
                self._bm25_index, self._postings = bm25, bm25.terms
                self.tokenizer = _lexicon_tokenizer(bm25.terms)
                self._chunks, self._index = chunks, index
                return
        else:
            raise ValueError('CIVIC_TOKENIZER must be kiwi or lexicon')

        packaged = self.index_path.with_suffix('.bm25.json')
        path = Path(os.getenv('CIVIC_CACHE_DIR', Path.home() / '.cache/civic-link')).expanduser() / packaged.name
        stored = {}
        for source in ((packaged,) if mode == 'lexicon' else (path, packaged)):
            try:
                data = json.loads(source.read_text(encoding='utf-8'))
                if isinstance(data, dict):
                    stored = data
                    break
            except (OSError, ValueError):
                continue
        counts = {}

        def document_counts(text):
            key = _bm25_key(text, version)
            row = stored.get(key)
            if not isinstance(row, dict) or not all(type(n) is int and n > 0 for n in row.values()):
                if mode == 'lexicon':
                    raise ValueError('BM25 문서 색인이 없거나 코퍼스와 일치하지 않습니다.')
                row = dict(Counter(tokenize(text)))
            counts[key] = row
            # The core uses Counter(tokenizer(...)), which also accepts a frequency map.
            return row

        self.tokenizer = document_counts
        try:
            super()._prepare()
        except Exception:
            self.tokenizer = None  # Release partial document counts on a failed load.
            raise
        self.tokenizer = _lexicon_tokenizer(self._postings) if mode == 'lexicon' else tokenize
        if mode == 'kiwi' and counts != stored:
            _publish_counts(path, counts)


class _WebGraph(GraphTool):
    """The core body budget does not include article catalogs or observed node lists."""

    _SCHOOL_CERTIFICATES = {'초·중·고 졸업증명', '초·중·고 졸업예정증명', '중·고 성적증명'}

    @staticmethod
    def _university_certificate(question):
        # The catalog's bare 졸업증명 and 성적증명 aliases only cover schools.
        # A university can also be the recipient of an explicitly named school record.
        text = ''.join(unicodedata.normalize('NFKC', question).split())
        return ('대학' in text and ('졸업' in text or '성적' in text)
                and not re.search(r'유치원|초등학교|중학교|고등학교|고교|초·중·고|중·고', text))

    def observe(self, question, *args, **kwargs):
        nodes = super().observe(question, *args, **kwargs)
        if self._university_certificate(question):
            nodes = [n for n in nodes if n['label'] not in self._SCHOOL_CERTIFICATES]
        return nodes[:18]

    @cached_property
    def citations(self):
        from .web_graph import law_index
        return law_index(self.graph, self.evidence)

    def _services(self, text):
        return [n for n in self.observe(text, [], [], []) if n['type'] == 'Service']

    def _has_subject(self, text):
        return self._university_certificate(text) or bool(self._services(text))

    def named_services(self, text):
        """Read both forms when a question names several entries in the local service index."""
        return [n['id'] for n in self._services(text)]

    def portal_services(self, text):
        """Resolve only explicit service names with complete, distinct portal documents."""
        services = self._services(text)
        if not 1 <= len(services) <= 2 or self._university_certificate(text):
            return []
        found = []
        for service in services:
            doc = self.graph.nodes[service['id']]['entry_source_document_id']
            row = self.documents.get(doc)
            if (not row or row['source_type'] != 'service_guide'
                    or not row['source_url'].startswith(('https://www.gov.kr/', 'https://m.gov.kr/'))
                    or not row['body'].startswith('서비스 개요\n')
                    or any(other['document_id'] == doc for other in found)):
                return []
            found.append({**service, 'document_id': doc})
        return found

    def followup_context(self, question, prior):
        """Keep the last named service for a short follow-up, but respect a topic change."""
        if not prior or len(question) >= 40 or self._has_subject(question):
            return ''
        latest = prior[0][:100]
        if len(prior) > 1 and len(latest) < 40 and not self._has_subject(latest):
            earlier = self._services(prior[1])
            if len(earlier) == 1:
                return f"{earlier[0]['label']} {latest}"
        return latest

    def matched_service(self, question, previous, ranked):
        """Use only unambiguous catalog aliases. A follow-up needs a matching search hit too."""
        for inherited, phrase in enumerate((question, previous)):
            if not phrase:
                continue
            services = self._services(phrase)
            if len(services) > 1 or (not services and self._university_certificate(phrase)):
                return None
            if services:
                service = services[0]
                doc = self.graph.nodes[service['id']]['entry_source_document_id']
                if inherited and not any(r.get('document_id') == doc for r in ranked[:4]):
                    return None
                return {**service, 'document_id': doc}
        return None

    def read(self, arguments):
        result = super().read(arguments)
        for key, limit in (('article_catalog', 12), ('candidates', 12), ('relations', self.max_relations)):
            rows = result.get(key, [])
            if len(rows) > limit:
                result['metadata'][key + '_total'] = len(rows)
                result['metadata']['truncated'] = True
                result[key] = rows[:limit]
        return result


class Retrieval:
    """Keep one per application, separate from per-conversation agent state."""

    def __init__(self, db_path: Path, graph_dir: Path):
        self.db_path = Path(db_path)
        self.graph_path = Path(graph_dir) / 'graph.json'
        self.index_path = Path(os.getenv('CIVIC_INDEX_PATH', ROOT / 'outputs/agent-index/civic-local.npz')).expanduser()
        self.reranker = os.getenv('CIVIC_RERANKER', 'compact')
        if self.reranker not in ('compact', 'fp32'):
            raise ValueError('CIVIC_RERANKER must be compact or fp32')
        default_bge = _BGE_FP32 if self.reranker == 'fp32' else _MODELS / 'reranker'
        self.bge_path = Path(os.getenv('BGE_MODEL_PATH', default_bge)).expanduser()
        self.embed_path = Path(os.getenv('CIVIC_EMBED_PATH', _MODELS / 'embedder')).expanduser()
        self.config = SearchConfig(candidate_k=int(os.getenv('CIVIC_CANDIDATE_K', '12')),
                                   result_k=int(os.getenv('CIVIC_RESULT_K', '8')))
        self.config.validate()
        self._graph = self._search = self._reranker = None
        self._graph_lock = Lock()
        self._search_lock = Lock()

    def validate(self) -> None:
        """Check local files and index schema without loading weights or making requests."""
        weights = (('model.safetensors', 'config.json') if self.reranker == 'fp32'
                   else ('model_quantized.onnx', 'model_quantized.data'))
        bm25 = () if os.getenv('CIVIC_TOKENIZER') == 'kiwi' else (_bm25_path(self.index_path),)
        for path in (self.db_path, self.graph_path, self.graph_path.with_suffix('.evidence.json'),
                     self.index_path, *bm25, self.embed_path / 'model_quantized.onnx',
                     self.embed_path / 'model_quantized.data', self.embed_path / 'tokenizer.json',
                     self.bge_path / 'tokenizer.json', *(self.bge_path / name for name in weights)):
            if not path.is_file() or not path.stat().st_size:
                raise FileNotFoundError(f'검색에 필요한 파일이 없습니다. {path.name}')
        try:
            with np.load(self.index_path, allow_pickle=False) as archive:
                metadata = json.loads(str(archive['metadata'].item()))
                if (set(archive.files) != {'chunk_ids', 'vectors', 'metadata'}
                        or metadata['version'] != INDEX_VERSION or metadata['passage_format'] != PASSAGE_FORMAT
                        or not metadata['encoder_fingerprint'] or not metadata['embedding_model']):
                    raise ValueError()
        except (BadZipFile, KeyError, ValueError, TypeError) as exc:
            raise ValueError('검색 인덱스 형식과 임베딩 모델 설정을 확인해 주세요.') from exc
        # DenseIndex.load and GraphTool.from_files verify model and corpus identity on first use.

    @property
    def graph(self) -> GraphTool:
        with self._graph_lock:
            if self._graph is None:
                self._graph = _WebGraph.from_files(db=self.db_path, graph_path=self.graph_path,
                                                    max_relations=8, max_evidence=8, max_body_chars=5000)
            return self._graph

    def unload(self):
        """Drop CPU sessions and graph cycles when the last client has gone idle."""
        with self._search_lock, self._graph_lock:
            if self._search is self._graph is self._reranker is None:
                return
            self._search = self._graph = self._reranker = None
            gc.collect()

    def _get_reranker(self):
        """Called under the search lock. Guide ranking does not require a dense index."""
        if self._reranker is None:
            if self.reranker == 'fp32':
                self._reranker = LocalBGEReranker(self.bge_path, device=_device(), threads=4, batch_size=8)
            else:
                from .web_reranker import CompactReranker
                self._reranker = CompactReranker(self.bge_path)
        return self._reranker

    def score_passages(self, query, passages):
        """Compare official guides with the same model used by hybrid retrieval."""
        with self._search_lock:
            return self._get_reranker().score(query, passages)

    def search(self, arguments: dict, *, progress=None) -> dict:
        # Serialize model initialization and inference, bounding peak memory on the host.
        with self._search_lock:
            if self._search is None:
                if progress:
                    progress('index')
                from .web_embed import LocalEmbedder
                self._search = _WebSearch(self.db_path, self.index_path, LocalEmbedder(self.embed_path),
                                          self._get_reranker(), self.config)
            return self._search.run(arguments, progress=progress)
