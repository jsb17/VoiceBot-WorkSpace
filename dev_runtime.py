"""Watch source changes, build frontend safely and restart the owned HTTP worker."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parent
STATE = ROOT / '.workspace-dev' / 'status.json'
SKIP = {'node_modules', '.venv', 'venv', '.git', 'dist', '__pycache__', '.workspace-dev', '.workspace-update-backups'}


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def fingerprint(paths):
    result = {}
    for path in sorted(set(paths)):
        try:
            if path.is_file():
                result[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            # The next pass will notice files that are temporarily unavailable during save.
            continue
    return result


def sources():
    front = list((ROOT / 'frontend').rglob('*'))
    back = list(ROOT.glob('*.py')) + [ROOT / 'services.json', ROOT / 'dev_reload.js']
    service_root = ROOT / 'Service'
    for directory in service_root.iterdir() if service_root.is_dir() else []:
        if not directory.is_dir() or directory.name.startswith('.'):
            continue
        if (directory / 'frontend').is_dir():
            front += list((directory / 'frontend').rglob('*'))
        if (directory / 'backend').is_dir():
            back += list((directory / 'backend').rglob('*.py'))
        if (directory / 'data-source.json').is_file():
            back.append(directory / 'data-source.json')
    front += [ROOT / name for name in ('build.mjs', 'package.json', 'package-lock.json', 'pnpm-lock.yaml')]
    return fingerprint(front), fingerprint(back)


def assets():
    return fingerprint((ROOT / 'dist').rglob('*'))


class Runtime:
    def __init__(self, args):
        self.args = args
        self.child = None
        self.version = secrets.token_hex(16)
        self.node = os.environ.get('VOICEBOT_NODE') or shutil.which('node')
        if not self.node:
            bundled = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe'
            if bundled.is_file():
                self.node = str(bundled)
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument('--port', type=int, default=8080)
        self.port = parser.parse_known_args(args)[0].port

    def status(self, *, building=False, error='', changed=False):
        if changed:
            self.version = secrets.token_hex(16)
        data = {'version': self.version, 'building': building, 'error': error}
        atomic_write(STATE, json.dumps(data, ensure_ascii=False).encode('utf-8'))

    def build(self):
        self.status(building=True)
        print('[watch] Building React...', flush=True)
        process = None
        try:
            if not self.node:
                raise RuntimeError('Node.js not found. Install Node.js or set VOICEBOT_NODE to node.exe.')
            with tempfile.TemporaryDirectory(prefix='build-', dir=STATE.parent) as folder:
                environment = {**os.environ, 'WORKSPACE_BUILD_DIR': folder}
                output = Path(folder) / 'build-output.log'
                # Log to a file: the watcher must not hang on a full stdout pipe.
                with output.open('w', encoding='utf-8') as log:
                    process = subprocess.Popen([self.node, str(ROOT / 'build.mjs')], cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT)
                    try:
                        process.wait(timeout=120)
                    except BaseException:
                        if process.poll() is None:
                            process.kill()
                        process.wait()
                        raise
                if process.returncode:
                    raise RuntimeError(output.read_text(encoding='utf-8', errors='replace')[-6000:])
                built = Path(folder)
                if not (built / 'index.html').is_file() or not (built / 'assets/app.js').is_file():
                    raise RuntimeError('Build did not produce index.html and assets/app.js.')
                # Publish complete files only after a successful build. Retain old chunks
                # so browsers on the previous version can finish loading their modules.
                for source in sorted((built / 'assets').rglob('*')):
                    if source.is_file():
                        atomic_write(ROOT / 'dist' / source.relative_to(built), source.read_bytes())
                if (built / 'build-meta.json').is_file():
                    atomic_write(ROOT / 'dist/build-meta.json', (built / 'build-meta.json').read_bytes())
                atomic_write(ROOT / 'dist/index.html', (built / 'index.html').read_bytes())
            self.status(changed=True)
            print('[watch] Build complete. Browsers will update automatically.', flush=True)
            return True
        except Exception as error:
            self.status(error=str(error))
            print('[watch] Build failed. Previous working screen retained.\n' + str(error), flush=True)
            return False

    def stop_worker(self):
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        self.child = None

    def start_worker(self):
        self.child = subprocess.Popen([sys.executable, str(ROOT / 'server.py'), *self.args], cwd=ROOT,
                                      env={**os.environ, 'VOICEBOT_WORKSPACE_WORKER': '1'})
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if self.child.poll() is not None:
                raise RuntimeError('HTTP worker exited. Check the port and workbook path above.')
            try:
                with opener.open(f'http://localhost:{self.port}/api/check', timeout=.5) as response:
                    if response.status == 200:
                        return
            except OSError:
                pass
            time.sleep(.2)
        raise RuntimeError('HTTP worker did not become ready.')

    def run(self):
        STATE.parent.mkdir(parents=True, exist_ok=True)
        # Only one supervisor may publish builds in a workspace at a time.
        # A Windows file lock is released by the OS even if the process crashes.
        lock = (STATE.parent / 'watch.lock').open('a+b')
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            if not lock.read(1):
                lock.write(b'0'); lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                lock.close()
                raise RuntimeError('Another watcher is already running in this workspace. Stop it first, or use --no-reload.')
        try:
            front, back = sources()
            self.build()
            if not (ROOT / 'dist/index.html').is_file():
                raise RuntimeError('No built site available. Fix the build error above.')
            built = assets()
            self.start_worker()
            print('[watch] Watching JSX, CSS, HTML, public assets and Python. Ctrl+C stops everything.', flush=True)
            while True:
                time.sleep(.6)
                next_front, next_back = sources()
                if next_front != front or next_back != back:
                    time.sleep(.35)
                    next_front, next_back = sources()
                if next_front != front:
                    front = next_front
                    self.build()
                    built = assets()
                if next_back != back:
                    back = next_back
                    print('[watch] Backend changed. Restarting HTTP worker...', flush=True)
                    self.stop_worker()
                    try:
                        self.start_worker()
                        self.status(changed=True)
                    except Exception as error:
                        self.stop_worker()
                        self.status(error='Backend restart failed: ' + str(error))
                        print('[watch] Backend failed. Fix and save Python code to retry.\n' + str(error), flush=True)
                    # Worker instance also changes the browser version after restart.
                external = assets()
                if external != built:
                    built = external
                    self.status(changed=True)
                if self.child is not None and self.child.poll() is not None:
                    raise RuntimeError('HTTP worker stopped. Fix the error and run python server.py again.')
        finally:
            self.stop_worker()
            lock.close()


def run():
    # Windows terminals may use cp949; esbuild diagnostics contain Unicode box
    # drawing characters. Logging must never stop the source watcher.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')
    runtime = Runtime(sys.argv[1:])
    try:
        runtime.run()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print('[watch] ' + str(error), file=sys.stderr, flush=True)
        raise SystemExit(1)
