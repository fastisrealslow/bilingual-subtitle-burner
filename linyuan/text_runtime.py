"""Shared CPU text model choices and Ollama weight provenance. No ASR settings."""
import hashlib
import json
import re

DEFAULT_MODEL = 'gemma4:12b-it-qat'
PREVIOUS_MODEL = 'qwen3.5:9b'
SUPPORTED_MODELS = (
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
