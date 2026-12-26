"""Select a local CPU model and publish its verified identity to later steps."""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
from text_runtime import PREVIOUS_MODEL, QWEN4_MODEL, THINK, normalize_digest, resolve_model
import qwen4_bootstrap as qwen4

QUANTIZATION = {
    'qwen3.5:9b-q8_0': 'Q8_0',
    'gemma4:12b-it-qat': 'Q4_0',
    'gemma4:12b-it-q4_K_M': 'Q4_K_M',
}


def api(path, payload=None):
    request = urllib.request.Request('http://127.0.0.1:11434/api/' + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=600 if payload else 30) as response:
        return json.load(response)


def warm(model):
    subprocess.run(['ollama', 'pull', model], check=True, timeout=1200)
    reply = api('chat', dict(model=model, messages=[dict(role='user', content='Reply ready')],
                             stream=False, think=THINK,
                             options=dict(temperature=0, num_predict=8, num_ctx=16384)))
    if (reply.get('done') is not True or str(reply.get('model')).lower() != model.lower()
            or not (reply.get('message') or {}).get('content', '').strip()):
        raise ValueError('No completed warmup from requested model')
    matches = [m for m in api('tags')['models'] if m.get('name', '').lower() == model.lower()]
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous Ollama model')
    digest = normalize_digest(matches[0]['digest'])
    quant = matches[0]['details']['quantization_level']
    if not digest or not re.fullmatch('[A-Z0-9_]+', quant):
        raise ValueError('Invalid Ollama model identity')
    if model in QUANTIZATION and quant != QUANTIZATION[model]:
        raise ValueError('Unexpected quantization')
    return digest, quant


def prepare(model, fallback=False):
    model = resolve_model(model)
    try:
        if model == QWEN4_MODEL:
            root = qwen4.install()
            return dict(RUN_TEXT_MODEL=model, LOCAL_LLM_MODEL=model, LOCAL_LLM_DIGEST=qwen4.DIGEST,
                        LOCAL_LLM_QUANTIZATION=qwen4.QUANT, LOCAL_LLM_SERVER_DIR=str(root))
        digest, quant = warm(model)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        if not fallback or model == PREVIOUS_MODEL:
            raise
        print(f'::warning::{model} failed ({type(exc).__name__}), retrying {PREVIOUS_MODEL}', flush=True)
        # Only the production job has a disposable, runner-local model store.
        scratch = os.environ.get('RUNNER_TEMP')
        isolated = scratch and os.environ.get('OLLAMA_MODELS') == str(Path(scratch) / 'production-ollama-models')
        for action in (('stop', 'rm') if isolated and model != QWEN4_MODEL else ()):
            try:
                subprocess.run(['ollama', action, model], timeout=30, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        model = PREVIOUS_MODEL
        digest, quant = warm(model)
    return dict(RUN_TEXT_MODEL=model, LOCAL_LLM_MODEL=model, LOCAL_LLM_DIGEST=digest,
                LOCAL_LLM_QUANTIZATION=quant)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=('select', 'production', 'verify', 'start', 'stop'))
    args = parser.parse_args()
    if args.stage in ('start', 'stop'):
        if args.stage == 'stop' and not os.environ.get('LOCAL_LLM_SERVER_DIR'):
            return
        if (os.environ.get('LOCAL_LLM_MODEL') != QWEN4_MODEL or
                normalize_digest(os.environ.get('LOCAL_LLM_DIGEST')) != qwen4.DIGEST):
            raise ValueError('Wrong identity for Qwen4 server')
        qwen4.manage(Path(os.environ['LOCAL_LLM_SERVER_DIR']), stop=args.stage == 'stop')
        return
    requested = os.environ.get('REQUESTED_TEXT_MODEL') or os.environ.get('RUN_TEXT_MODEL') or 'default'
    model = resolve_model(None if requested == 'default' else requested)
    if args.stage == 'select':
        values = dict(RUN_TEXT_MODEL=model)
    else:
        values = prepare(model, fallback=args.stage == 'production' and requested == 'default')
        print(f"requested={model} actual={values['RUN_TEXT_MODEL']} think=false "
              f"quant={values['LOCAL_LLM_QUANTIZATION']} digest={values['LOCAL_LLM_DIGEST']}")
    try:
        with open(os.environ['GITHUB_ENV'], 'a') as env:
            for key, value in values.items():
                print(f'{key}={value}', file=env)
    except BaseException:
        if values.get('LOCAL_LLM_SERVER_DIR'):
            qwen4.manage(Path(values['LOCAL_LLM_SERVER_DIR']), stop=True)
        raise


if __name__ == '__main__':
    def cancel(*_):
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, cancel)
    main()
