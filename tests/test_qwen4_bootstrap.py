"""Offline checks only. Never download a model or launch a real server here."""
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / d) for d in ('scripts', 'linyuan')]
import prepare_linyuan_text as runner
import qwen4_bootstrap as q
import text_runtime as runtime


@pytest.fixture
def job(monkeypatch, tmp_path):
    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))
    monkeypatch.setenv('GITHUB_ENV', str(tmp_path / 'env'))
    monkeypatch.setattr(runtime, 'DEFAULT_MODEL', q.QWEN4_MODEL)
    monkeypatch.setattr(q.shutil, 'disk_usage', lambda _: SimpleNamespace(free=30 * 1024**3))
    monkeypatch.setattr(q.subprocess, 'run', Mock(side_effect=AssertionError('external command')))
    monkeypatch.setattr(q.subprocess, 'Popen', Mock(side_effect=AssertionError('external process')))
    monkeypatch.setattr(q, 'healthy', Mock(return_value=True))
    monkeypatch.setattr(runtime.http.client, 'HTTPConnection', Mock(side_effect=AssertionError('external request')))
    monkeypatch.setattr(runner, 'warm', Mock(return_value=('a' * 64, 'Q4_K_M')))
    return tmp_path.resolve()


@pytest.mark.parametrize('stage,selection,allow', [('production','default',True),
    ('verify','default',False), ('production',q.QWEN4_MODEL,False), ('verify',q.QWEN4_MODEL,False)])
def test_low_disk_fallback_only_for_production_default(job, monkeypatch, stage, selection, allow):
    monkeypatch.setattr(q.shutil, 'disk_usage', lambda _: SimpleNamespace(free=0))
    monkeypatch.setenv('REQUESTED_TEXT_MODEL', selection)
    monkeypatch.setenv('OLLAMA_MODELS', str(job / 'production-ollama-models'))
    monkeypatch.setattr(sys, 'argv', ['prepare', stage])
    if allow:
        runner.main()
        runner.warm.assert_called_once_with(runtime.PREVIOUS_MODEL)
        assert 'LOCAL_LLM_MODEL=' + runtime.PREVIOUS_MODEL in (job/'env').read_text()
        assert 'LOCAL_LLM_SERVER_DIR' not in (job/'env').read_text()
    else:
        with pytest.raises(OSError, match='disk space'):
            runner.main()
        runner.warm.assert_not_called()
        assert not (job/'env').exists()


def test_https_and_sha(job, monkeypatch):
    path = job/'download'
    path.write_bytes(b'wrong')
    run = Mock()
    monkeypatch.setattr(q.subprocess, 'run', run)
    with pytest.raises(ValueError, match='SHA'):
        q.download('https://example.invalid/model', path, 'a'*64)
    assert run.call_args.args[0].count('=https') == 2
    q.download('https://example.invalid/model', path, hashlib.sha256(b'wrong').hexdigest())


@pytest.fixture
def files(job, monkeypatch):
    def download(url, path, sha):
        path.write_bytes(b'test')
        if path.name == q.ARCHIVE:
            (path.parent/'llama-server').touch()

    monkeypatch.setattr(q, 'download', Mock(side_effect=download))
    monkeypatch.setattr(q.subprocess, 'run', Mock())
    return job


def test_pins_identity_and_restart(files, monkeypatch):
    launch = Mock()
    monkeypatch.setattr(q, 'launch', launch)
    monkeypatch.setenv('REQUESTED_TEXT_MODEL', 'default')
    monkeypatch.setattr(sys, 'argv', ['prepare', 'verify'])
    runner.main()
    env = dict(line.split('=',1) for line in (files/'env').read_text().splitlines())
    root = Path(env['LOCAL_LLM_SERVER_DIR'])
    assert root.parent == files
    assert env['LOCAL_LLM_MODEL'] == env['RUN_TEXT_MODEL'] == q.QWEN4_MODEL
    assert env['LOCAL_LLM_QUANTIZATION'] == 'UD_IQ2_XXS'
    assert env['LOCAL_LLM_DIGEST'] == q.DIGEST and len(q.DIGEST) == 64
    archive, *shards = [c.args for c in q.download.call_args_list]
    assert archive == ('https://github.com/ggml-org/llama.cpp/releases/download/b13721/llama-b13721-bin-ubuntu-x64.tar.gz',
                       root/q.ARCHIVE, 'c88b424a2f51751706c078811b5927c11c2d7d22b720678470d06caf86cad8ac')
    assert [s[2] for s in shards] == ['a3279790ac5ed52479275f9d7877f473f98261620541184d51a46d4414e2cc3b',
                                       '419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4']
    for i, (url, path, sha) in enumerate(shards,1):
        assert url.endswith('/3260a77d6f04ad2a5b227b1915b6a1d148140fad/UD-IQ2_XXS/' + path.name)
        assert path.name.endswith(f'0000{i}-of-00002.gguf')
    for k,v in env.items():
        monkeypatch.setenv(k,v)
    for stage in ('stop','stop','start'):
        monkeypatch.setattr(sys, 'argv', ['prepare',stage])
        runner.main()
    assert launch.call_count == 2 and q.download.call_count == 3
    shards[1][1].write_bytes(b'changed')
    with pytest.raises(ValueError, match='changed'):
        runner.main()
    monkeypatch.setenv('LOCAL_LLM_DIGEST','b'*64)
    with pytest.raises(ValueError, match='identity'):
        runner.main()
    runner.warm.assert_not_called()


@pytest.mark.parametrize('failure', ['occupied','exited','bad-model','cut-off','empty','invalid-json'])
def test_launch_failure_cleans_own_child_before_fallback(files, monkeypatch, failure):
    child = Mock(pid=99)
    child.poll.return_value = 1 if failure == 'exited' else None
    popen = Mock(return_value=child)
    monkeypatch.setattr(q.subprocess,'Popen',popen)
    monkeypatch.setattr(q,'process_id',lambda pid,root:[pid,'123'])
    monkeypatch.setattr(q,'listening',lambda pid: failure!='occupied')
    if failure == 'occupied':
        monkeypatch.setattr(q.time,'monotonic',Mock(side_effect=[0,1,200]))
        monkeypatch.setattr(q.time,'sleep',Mock())
    def request(method, path, raw, headers):
        body = json.loads(raw)
        assert failure not in ('occupied','exited')
        assert path == '/v1/chat/completions' and body['model'] == q.QWEN4_MODEL
        assert body['chat_template_kwargs'] == dict(enable_thinking=False,reasoning_effort='off')
        value = dict(model='wrong' if failure=='bad-model' else q.QWEN4_MODEL,
                    choices=[dict(finish_reason='length' if failure=='cut-off' else 'stop',
                                  message=dict(content={'empty':'','invalid-json':'oops'}.get(failure,'{}')))])
        conn.getresponse.return_value = Mock(status=200, read=Mock(return_value=json.dumps(value)))
    conn = Mock(request=Mock(side_effect=request))
    monkeypatch.setattr(runtime.http.client, 'HTTPConnection', Mock(return_value=conn))
    assert runner.prepare(q.QWEN4_MODEL, fallback=True)['LOCAL_LLM_MODEL'] == runtime.PREVIOUS_MODEL
    child.kill.assert_called_once()
    child.wait.assert_called_once()
    assert not list(files.iterdir())
    cmd = popen.call_args.args[0]
    for flag, val in [('-c','16384'),('-ngl','0'),('-ctk','q8_0'),('-ctv','q8_0'),
                      ('--host','127.0.0.1'),('--port','8080'),('-a',q.QWEN4_MODEL)]:
        assert cmd[cmd.index(flag)+1] == val


def test_reused_pid_never_signalled(job, monkeypatch):
    state = job/'pid.json'
    state.write_text('[42,"old"]')
    monkeypatch.setattr(os,'pidfd_open',lambda pid: 88,raising=False)
    monkeypatch.setattr(os,'close',Mock())
    monkeypatch.setattr(q.select,'poll',lambda:Mock(poll=Mock(return_value=[])))
    monkeypatch.setattr(q,'process_id',lambda pid,root:[pid,'new'])
    send = Mock()
    monkeypatch.setattr(signal,'pidfd_send_signal',send,raising=False)
    with pytest.raises(ValueError, match='Stale'):
        q.existing(job,True)
    send.assert_not_called()


def test_refuse_foreign_directory(job):
    with pytest.raises(ValueError):
        q.manage(job, stop=True)


def test_restart_keeps_live_server_and_stop_waits_for_exact_process(files, monkeypatch):
    child = Mock(pid=87)
    child.poll.return_value = None
    popen = Mock(return_value=child)
    monkeypatch.setattr(q.subprocess,'Popen',popen)
    monkeypatch.setattr(q,'process_id',lambda pid,root:[pid,'123'])
    monkeypatch.setattr(q,'listening',lambda pid: pid==87)
    monkeypatch.setattr(q,'qwen4_chat',Mock(return_value=dict(done_reason='stop',message=dict(content='{"ok":true}'))))
    root = q.install()
    assert json.loads((root/'pid.json').read_text()) == [87,'123']
    monkeypatch.setattr(os,'pidfd_open',lambda pid: 88,raising=False)
    monkeypatch.setattr(os,'close',Mock())
    monkeypatch.setattr(q.select,'poll',lambda:Mock(poll=Mock(side_effect=lambda ms: [88] if ms else [])))
    send = Mock()
    monkeypatch.setattr(signal,'pidfd_send_signal',send,raising=False)
    q.manage(root)
    popen.assert_called_once()
    q.qwen4_chat.assert_called_once()
    send.assert_not_called()
    q.manage(root, stop=True)
    send.assert_called_once_with(88, signal.SIGTERM)
    assert not (root/'pid.json').exists()
