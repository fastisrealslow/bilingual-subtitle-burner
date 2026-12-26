"""Shared CPU text model choices and local weight provenance. No ASR settings."""
import hashlib
import http.client
import json
import re

PREVIOUS_MODEL = 'qwen3.5:9b'
QWEN4_MODEL = 'unsloth/Qwen4-35B-A3B-GGUF'
DEFAULT_MODEL = QWEN4_MODEL
QWEN4_URL = 'http://127.0.0.1:8080/v1/chat/completions'
SUPPORTED_MODELS = (
    QWEN4_MODEL,
    'qwen3:4b', 'qwen3:4b-instruct-2507-q4_K_M', 'qwen3:8b',
    PREVIOUS_MODEL, 'qwen3.5:9b-q8_0', 'gemma4:12b-it-qat', 'gemma4:12b-it-q4_K_M',
)
THINK = False


def resolve_model(value=None):
    """Validate a workflow input. Keep the default separate from explicit selections."""
    model = (value or '').strip() or DEFAULT_MODEL
    if model not in SUPPORTED_MODELS:
        raise ValueError('Unsupported production CPU text model')
    return model


def normalize_digest(value):
    raw = (value or '').strip().lower()
    if not raw:
        return None
    digest = raw.removeprefix('sha256:')
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('LOCAL_LLM_DIGEST must be a SHA-256 digest')
    return digest


def request_hash(identity):
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def qwen4_chat(messages, temperature, max_tokens, seed, schema, timeout):
    """Use only the loopback llama.cpp listener. No redirects, proxies or cloud credentials."""
    payload = dict(model=QWEN4_MODEL, messages=messages, stream=False,
                   temperature=temperature, seed=seed, max_tokens=max_tokens,
                   chat_template_kwargs=dict(enable_thinking=THINK, reasoning_effort='off'))
    payload['response_format'] = (dict(type='json_schema', json_schema=dict(
        name='answer', strict=True, schema=schema)) if schema else dict(type='json_object'))
    conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=timeout)
    try:
        conn.request('POST', '/v1/chat/completions', json.dumps(payload).encode(),
                     {'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f'Local llama.cpp HTTP {response.status}')
        result = json.load(response)
    finally:
        conn.close()
    if result.get('model') != QWEN4_MODEL or len(result['choices']) != 1:
        raise ValueError('Unexpected local llama.cpp model or response')
    choice = result['choices'][0]
    if choice['finish_reason'] not in ('stop', 'length'):
        raise ValueError('Incomplete local llama.cpp response')
    message = choice['message']
    if message.get('reasoning_content') or message.get('reasoning'):
        raise ValueError('Unexpected reasoning in non-thinking mode')
    if not isinstance(message.get('content'), str) and choice['finish_reason'] != 'length':
        raise ValueError('Missing local llama.cpp text')
    usage = result.get('usage') or {}
    return dict(message=message, done_reason=choice['finish_reason'],
                prompt_eval_count=usage.get('prompt_tokens'), eval_count=usage.get('completion_tokens'))


def local_model(value):
    # A bare local CLI has no Actions runner or provisioned GGUF server.
    # Jobs export their selected model explicitly after verification.
    if (value or '').strip():
        return value.strip()
    return PREVIOUS_MODEL if DEFAULT_MODEL == QWEN4_MODEL else DEFAULT_MODEL
