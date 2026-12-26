"""Single-use automatic copy worker. The parent owns both model lifetimes."""
import json
import os
from pathlib import Path
import re
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_linyuan_text as prepare
from text_runtime import PREVIOUS_MODEL

DIGEST = '56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90'
HOST = 'http://127.0.0.1:11434'
FIELDS = {'cues', 'sel', 'speaker', 'occasion', 'suffix', 'existing_titles',
          'require_quote', 'source_sha256', 'story_evidence'}


def request_for(work):
    if (os.getenv('LINYUAN_COPY_RETRY_WORKER') != '1'
            or os.getenv('LINYUAN_AUTOMATIC_ONLY') != 'true'
            or os.getenv('TEXT_BACKEND') != 'local'
            or any(os.getenv(key) for key in (
                'LINYUAN_TITLE_HANDOFF', 'LINYUAN_TITLE_HANDOFF_MODEL_DIGEST',
                'TITLE_HANDOFF_RUN', 'TITLE_HANDOFF_ARTIFACT', 'REVIEWED_PARTS',
                'RUN_REVIEWED_PARTS', 'REPAIR_BVID'))):
        raise ValueError('Copy retry requires automatic local production')
    request = json.loads((work / 'request.json').read_text(encoding='utf-8'))
    if (not isinstance(request, dict) or set(request) != FIELDS
            or not re.fullmatch(r'[a-zA-Z0-9_-]*', request['suffix'])
            or request['require_quote'] is not (request['suffix'] != '_full')
            or not isinstance(request['cues'], list)
            or not isinstance(request['sel'], list) or not request['sel']
            or any(type(i) is not int or not 0 <= i < len(request['cues']) for i in request['sel'])):
        raise ValueError('Invalid automatic copy request')
    for name in ('.llm_cache', 'copywrite' + request['suffix'] + '.json', 'result.json', 'result.tmp'):
        if os.path.lexists(work / name):
            raise ValueError('Copy retry needs a fresh directory')
    return request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def configure():
    if PREVIOUS_MODEL != 'qwen3.5:9b':
        raise ValueError('Unexpected fallback model')
    for key in list(os.environ):
        if key.startswith('LOCAL_LLM_SERVER_') or key in (
                'LOCAL_LLM_MODEL', 'LOCAL_LLM_URL', 'LOCAL_LLM_DIGEST',
                'LOCAL_LLM_QUANTIZATION', 'RUN_TEXT_MODEL', 'TEXT_RUNTIME_UNAVAILABLE'):
            del os.environ[key]
    os.environ['OLLAMA_HOST'] = HOST
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()))
    digest, quant = prepare.warm(PREVIOUS_MODEL)
    if (digest, quant) != (DIGEST, 'Q4_K_M'):
        raise ValueError('Unverified retry weights')
    os.environ.update(LOCAL_LLM_MODEL=PREVIOUS_MODEL, RUN_TEXT_MODEL=PREVIOUS_MODEL,
                      LOCAL_LLM_DIGEST=digest, LOCAL_LLM_QUANTIZATION=quant,
                      LOCAL_LLM_URL=HOST + '/api/chat')


def verify(p, request, result):
    transcript = ''.join(request['cues'][i]['text'] for i in request['sel'])
    identity = result['copy_identity']
    proof = result['title_rewrite']
    review = proof['review']
    quoted = (review.get('method') == 'source_quote'
              and review.get('attribution') == 'reader_guest_passage'
              and bool(review.get('readability_review')))
    if (identity.get('text_model') != PREVIOUS_MODEL or identity.get('model_digest') != DIGEST
            or identity.get('text_backend') != 'local'
            or identity.get('transcript_sha256') != p.editorial.text_digest(transcript)
            or identity.get('speaker') != request['speaker'] or identity.get('occasion') != request['occasion']
            or identity.get('story_evidence') != request['story_evidence']
            or any(identity.get(k) for k in ('reviewed_title', 'reviewed_cover', 'prefer_reviewed_quote'))
            or result.get('reviewed_title_record') or result.get('title_quality_verified') is not True
            or (review.get('method') != 'cpu_text_review' and not quoted)
            or not result.get('cover_title') or result['cover_title'] != proof.get('cover')
            or p.title_quality_error(result['title'], request['speaker'], transcript,
                                     request['existing_titles'], require_quote=request['require_quote'],
                                     rewrite_proof=proof)):
        raise ValueError('Unverified retry copy')


def run(work):
    request = request_for(work)
    configure()
    import produce_cn as p
    if (not p.automatic_only() or p.TEXT_BACKEND != 'local' or p.LOCAL_LLM_MODEL != PREVIOUS_MODEL
            or p.LOCAL_LLM_DIGEST != DIGEST or p.LOCAL_LLM_URL != HOST + '/api/chat'
            or not hasattr(p, 'LLM_CACHE_DIR')):
        raise ValueError('Wrong retry runtime')
    p.LLM_CACHE_DIR = work / '.llm_cache'
    result = p.copywrite(api_key='', work=work, **request)
    verify(p, request, result)
    tmp = work / 'result.tmp'
    with tmp.open('x', encoding='utf-8') as output:
        json.dump(result, output, ensure_ascii=False, allow_nan=False)
    tmp.replace(work / 'result.json')


if __name__ == '__main__':
    (directory,) = sys.argv[1:]
    run(Path(directory).resolve(strict=True))
