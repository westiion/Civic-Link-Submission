"""Run the kiosk with the verified Windows dependencies and team server."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'server'
FILES = ('index.html', 'style.css', 'agent.js', 'app.js', 'welfare-graph.js',
         'ieumi.png', 'recipient.png', 'pretendard.woff2', 'OFL.txt')


def prepare():
    required = ('data/corpus/corpus.sqlite', 'data/graph/graph.json', 'data/graph/graph.evidence.json',
                'outputs/agent-index/civic-local.npz', 'outputs/agent-index/civic-local.bm25.npz',
                *(f'data/web-models/{model}/{name}' for model in ('embedder', 'reranker')
                  for name in ('model_quantized.onnx', 'model_quantized.data', 'tokenizer.json')))
    if not all((APP / name).is_file() for name in required):
        raise SystemExit('Incomplete runtime. Extract the full Windows ZIP from Releases. See README.md.')
    dist = APP / 'web/dist'
    kiosk = dist / 'kiosk-local'
    kiosk.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        shutil.copyfile(ROOT / 'kiosk' / name, kiosk / name)
    # The published HTML has no agent script. Enable it only in this loopback build.
    entry = kiosk / 'index.html'
    html = entry.read_text(encoding='utf8').replace("connect-src 'none'", "connect-src 'self'")
    version = hashlib.sha256((kiosk / 'agent.js').read_bytes()).hexdigest()[:12]
    script = f'<script src="agent.js?v={version}"></script>'
    entry.write_text(html.replace('</html>', script + '\n</html>'), encoding='utf8')
    (dist / 'index.html').write_text(
        '<!doctype html><meta http-equiv="refresh" content="0;url=/kiosk-local/">',
        encoding='utf8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--check-runtime', action='store_true')
    parser.add_argument('--headless', action='store_true')
    args = parser.parse_args()
    prepare()
    if args.prepare:
        return
    cmd = [str(APP / 'runtime/python.exe'), '-B', '-X', 'utf8', 'scripts/launch_web.py']
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('CIVIC_')}
    env.update(OPENBLAS_NUM_THREADS='1', TOKENIZERS_PARALLELISM='false')
    if args.check_runtime:
        return subprocess.call(cmd + ['--check-runtime'], cwd=APP, env=env)
    cmd.extend(['--no-browser', '--owner-pid', str(os.getpid()), '--port', '8126'])
    with subprocess.Popen(cmd, cwd=APP, env=env, stdout=subprocess.PIPE,
                          text=True, encoding='utf8') as proc:
        try:
            for line in proc.stdout:
                if line.strip().isdigit():
                    url = f'http://127.0.0.1:{int(line)}/kiosk-local/'
                    print(url, flush=True)
                    if not args.headless:
                        webbrowser.open(url)
                    print('Keep this window open. Ctrl+C to stop.', flush=True)
            return proc.wait()
        except KeyboardInterrupt:
            if proc.poll() is None:
                proc.terminate()


if __name__ == '__main__':
    raise SystemExit(main())
