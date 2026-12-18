"""Launch the local Civic-Link chat from a checkout or PyInstaller bundle."""

import argparse
import asyncio
import errno
import gzip
import os
from pathlib import Path
import shutil
import signal
import socket
import sys
import tempfile
import webbrowser

if getattr(sys, 'frozen', False):
    ROOT = Path(sys._MEIPASS)
else:
    from _bootstrap import ROOT

import uvicorn

HOST = '127.0.0.1'


def corpus_path(root: Path, temporary: Path) -> Path:
    corpus = root / 'data/corpus'
    # Packaged snapshots are used in place. Only session state needs writable storage.
    snapshot = corpus / 'corpus.sqlite'
    if snapshot.is_file():
        return snapshot
    database = corpus / 'civic.sqlite'
    if database.is_file():
        return database
    # A fresh checkout or an older portable folder may have only the archive.
    database = temporary / 'civic.sqlite'
    with gzip.open(corpus / 'corpus.sqlite.gz', 'rb') as archive, database.open('wb') as target:
        shutil.copyfileobj(archive, target, length=256 * 1024)
    return database


def configure_runtime(root: Path, temporary: Path) -> None:
    """Build paths at launch, including when the extracted folder has been moved."""
    # macOS freezes the launcher. Windows ships an embedded Python alongside it.
    # A source checkout can use the same model assets with a local dev endpoint.
    release = getattr(sys, 'frozen', False) or (root / 'runtime/python312._pth').is_file()
    if release:
        os.environ['CIVIC_REQUIRE_TEAM_CODE'] = '1'
        os.environ.update(CIVIC_CANDIDATE_K='12', CIVIC_RESULT_K='8')
    elif not os.environ.get('CIVIC_CHAT_ENDPOINT'):
        # Source launches use the team service too, unless explicitly set up for local development.
        os.environ.setdefault('CIVIC_REQUIRE_TEAM_CODE', '1')
    models = root / 'data/web-models'
    if models.is_dir() or release:
        os.environ.update(
            CIVIC_RERANKER='compact',
            CIVIC_TOKENIZER='lexicon',
            CIVIC_EMBED_PATH=str(models / 'embedder'),
            BGE_MODEL_PATH=str(models / 'reranker'),
            CIVIC_INDEX_PATH=str(root / 'outputs/agent-index/civic-local.npz'),
            CIVIC_CACHE_DIR=str(temporary),
            HF_HUB_OFFLINE='1',
        )
        import certifi
        os.environ.setdefault('SSL_CERT_FILE', certifi.where())
    os.environ.setdefault('TOKENIZERS_PARALLELISM', 'false')
    os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')


def bind_local(sock: socket.socket, port: int) -> int:
    if sys.platform == 'win32':
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        # A quick relaunch can otherwise switch ports just because a prior tab closed.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((HOST, port))
    except OSError as error:
        if error.errno not in (errno.EADDRINUSE, errno.EACCES):
            raise
        # Retain the socket to avoid a race between probing and serving.
        sock.bind((HOST, 0))
    return sock.getsockname()[1]


def check_runtime(db_path: Path, graph_dir: Path) -> None:
    """Exercise the extracted runtime without opening a port or contacting a service."""
    import ssl
    from civic_link.web_retrieval import Retrieval

    if not ssl.create_default_context().get_ca_certs():
        raise RuntimeError('Missing trusted CA certificates')
    tools = Retrieval(db_path, graph_dir)
    tools.validate()
    question = '주민등록등본 온라인 발급'
    result = tools.search({'query': question})
    if result['status'] != 'ok' or not all('bge_relevance' in row['metadata'] for row in result['evidence']):
        raise RuntimeError(result.get('error', {}).get('message', 'Search or reranking failed'))
    service = tools.graph.matched_service(question, '', result['evidence'])
    if not service or not tools.graph.run({'mode': 'direct', 'target_type': 'node',
                                           'target_id': service['id']})['evidence']:
        raise RuntimeError('Graph lookup failed')
    tools.unload()
    print('Verified TLS, hybrid search, reranking and graph lookup.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--check-runtime', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--port', type=int, default=8000, help='Preferred loopback port')
    parser.add_argument('--owner-pid', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error('--port must be between 0 and 65535')

    web_dir = ROOT / 'web/dist'
    if not (web_dir / 'index.html').is_file():
        parser.error('Missing web/dist/index.html. Run npm --prefix web run build first.')

    class LocalServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                if args.owner_pid:
                    print(self.config.port, flush=True)
                    return
                url = f'http://{HOST}:{self.config.port}/'
                print(f'Civic-Link   {url}   (Ctrl+C to stop)', flush=True)
                if not args.no_browser:
                    asyncio.get_running_loop().run_in_executor(None, webbrowser.open, url)

        async def on_tick(self, counter):
            # A menu-bar launcher crash must not leave an orphan API process.
            if args.owner_pid and os.getppid() != args.owner_pid:
                return True
            return await super().on_tick(counter)

    with tempfile.TemporaryDirectory(prefix='civic-link-') as work, socket.socket() as sock:
        configure_runtime(ROOT, Path(work))
        from civic_link.webapp import create_app
        database = corpus_path(ROOT, Path(work))
        graph_dir = ROOT / 'data/graph'
        if args.check_runtime:
            check_runtime(database, graph_dir)
            return
        app = create_app(web_dir=web_dir, db_path=database, graph_dir=graph_dir, state_dir=Path(work))
        config = uvicorn.Config(
            app, host=HOST, port=bind_local(sock, args.port), proxy_headers=False,
            loop='asyncio', http='h11', ws='none', access_log=False, log_level='warning',
        )
        LocalServer(config).run(sockets=[sock])


if __name__ == '__main__':
    # Uvicorn re-raises SIGTERM after draining requests. Unwind the context
    # manager on a menu-bar quit so the temporary corpus and paused DB go too.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
