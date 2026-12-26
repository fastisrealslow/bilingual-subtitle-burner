"""Pinned CPU-only llama.cpp backend for a single Linux Actions job."""
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import tempfile
import time

from text_runtime import QWEN4_MODEL, qwen4_chat

QUANT = 'UD_IQ2_XXS'
REVISION = '3260a77d6f04ad2a5b227b1915b6a1d148140fad'
BUILD = 'b13721'
ARCHIVE = f'llama-{BUILD}-bin-ubuntu-x64.tar.gz'
ENGINE_SHA = 'c88b424a2f51751706c078811b5927c11c2d7d22b720678470d06caf86cad8ac'
SHARDS = {
    'Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf': 'a3279790ac5ed52479275f9d7877f473f98261620541184d51a46d4414e2cc3b',
    'Qwen4-35B-A3B-UD-IQ2_XXS-00002-of-00002.gguf': '419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4',
}
DIGEST = hashlib.sha256(json.dumps(dict(model=QWEN4_MODEL, revision=REVISION, shards=SHARDS,
    engine=ENGINE_SHA, quantization=QUANT), sort_keys=True).encode()).hexdigest()


def download(url, path, expected):
    subprocess.run(['curl', '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
                    '--retry', '3', '--max-time', '720', '-o', str(path), url],
                   timeout=1200, check=True)
    with path.open('rb') as fp:
        if hashlib.file_digest(fp, 'sha256').hexdigest() != expected:
            raise ValueError(f'Unexpected SHA-256 for {path.name}')


def executable(root):
    tool, = root.rglob('llama-server')
    if not tool.is_file() or tool.is_symlink() or not tool.resolve().is_relative_to(root):
        raise ValueError('Invalid llama-server path')
    return tool


def identity(root):
    # Reuse verified files across ASR restarts without reading both shards into cache.
    files = {}
    for path in [executable(root), *(root / name for name in SHARDS)]:
        st = path.stat()
        files[str(path.relative_to(root))] = [st.st_ino, st.st_size, st.st_ctime_ns]
    return dict(digest=DIGEST, files=files)


def healthy():
    conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=2)
    try:
        conn.request('GET', '/health')
        response = conn.getresponse()
        return response.status == 200 and json.load(response).get('status') == 'ok'
    finally:
        conn.close()


def warmup():
    response = qwen4_chat([dict(role='user', content='Reply only with {"ok":true}')],
                          temperature=0, max_tokens=32, seed=1, schema=None, timeout=120)
    if (response['done_reason'] != 'stop'
            or not isinstance(json.loads(response['message']['content']), dict)):
        raise ValueError('Invalid Qwen4 chat warmup')


def process_id(pid, root):
    proc = Path('/proc') / str(pid)
    start = (proc / 'stat').read_text().rsplit(')', 1)[1].split()[19]
    if proc.stat().st_uid != os.getuid() or (proc / 'exe').readlink() != executable(root):
        raise ValueError('Unrelated llama-server process')
    return [pid, start]


def listening(pid):
    sockets = {f'socket:[{row[9]}]' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]
               if (row := line.split())[1] == '0100007F:1F90' and row[3] == '0A'}
    for fd in (Path('/proc') / str(pid) / 'fd').iterdir():
        try:
            if os.readlink(fd) in sockets:
                return True
        except FileNotFoundError:
            continue
    return False


def existing(root, stop):
    state = root / 'pid.json'
    if not state.exists():
        return False
    saved = json.loads(state.read_text())
    pid, _ = saved
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        state.unlink()
        return False
    try:
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        if not poll.poll(0):
            if process_id(pid, root) != saved:
                raise ValueError('Stale llama-server PID')
            if not stop:
                if listening(pid) and healthy() and not poll.poll(0):
                    return True
                raise ValueError('Existing llama-server is unavailable')
            # A pidfd cannot be retargeted by PID reuse between check and signal.
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    signal.pidfd_send_signal(fd, sig)
                except ProcessLookupError:
                    break
                if poll.poll(10000):
                    break
            else:
                raise TimeoutError('llama-server did not exit')
        state.unlink()
        return False
    finally:
        os.close(fd)


def launch(root):
    tool = executable(root)
    cmd = [str(tool), '-m', str(root / next(iter(SHARDS))), '-a', QWEN4_MODEL,
           '-c', '16384', '-np', '1', '-ngl', '0', '-t', '4', '-fa', 'on',
           '-ctk', 'q8_0', '-ctv', 'q8_0', '--jinja', '--min-p', '0',
           '--host', '127.0.0.1', '--port', '8080']
    env = {k: os.environ[k] for k in ('PATH', 'RUNNER_TRACKING_ID') if k in os.environ}
    env.update(LD_LIBRARY_PATH=str(tool.parent), HOME=str(root))
    with (root / 'server.log').open('ab') as log:
        child = subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, env=env, start_new_session=True)
    state = root / 'pid.json'
    try:
        state.write_text(json.dumps(process_id(child.pid, root)))
        deadline = time.monotonic() + 165
        while child.poll() is None and time.monotonic() < deadline:
            try:
                if listening(child.pid) and healthy():
                    break
            except (OSError, ValueError, http.client.HTTPException):
                pass
            time.sleep(1)
        else:
            raise ValueError('llama-server exited or failed readiness')
        warmup()
        if child.poll() is not None or not listening(child.pid):
            raise ValueError('llama-server exited during warmup')
    except BaseException:
        child.kill()
        child.wait(timeout=15)
        state.unlink(missing_ok=True)
        raise


def manage(root, stop=False):
    temp = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    if (root.parent != temp or not root.name.startswith('linyuan-qwen4-') or root.is_symlink()
            or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077):
        raise ValueError('Invalid Qwen4 working directory')
    with (root / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not stop and json.loads((root / 'verified.json').read_text()) != identity(root):
            raise ValueError('Qwen4 files changed after verification')
        if not existing(root, stop) and not stop:
            launch(root)


def install():
    temp = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    if shutil.disk_usage(temp).free < 25_000_000 * 1024:
        raise OSError('Insufficient disk space for Qwen4')
    root = Path(tempfile.mkdtemp(prefix='linyuan-qwen4-', dir=temp))
    try:
        download(f'https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/{ARCHIVE}',
                 root / ARCHIVE, ENGINE_SHA)
        subprocess.run(['tar', '-xzf', ARCHIVE], cwd=root, timeout=120, check=True)
        (root / ARCHIVE).unlink()
        for name, sha in SHARDS.items():
            download(f'https://huggingface.co/{QWEN4_MODEL}/resolve/{REVISION}/UD-IQ2_XXS/{name}',
                     root / name, sha)
        (root / 'verified.json').write_text(json.dumps(identity(root)))
        manage(root)
        return root
    except BaseException:
        shutil.rmtree(root)
        raise
