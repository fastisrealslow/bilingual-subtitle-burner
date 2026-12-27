"""Second opinions on disputed, timed text. Never grants content approval."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import wave

from audio_consensus import _pair, correct
from audio_preprocessing import asr_args, policy
from editorial_evidence import sentences
from editorial_policy import text_digest
from transcript_impact import protected, ACTION, VALUE


def _spans(rows, issues):
    """Keep one entry per objection. Only evidence collection may skip None."""
    text = ''.join(c['text'] for c in rows)
    if not issues:
        return []
    # Use the reviewer's sentence boundaries. Repeated punctuation can leave
    # gaps between units, so their lengths alone do not give source offsets.
    units = []
    cursor = 0
    for unit in sentences(text):
        start = text.index(unit, cursor)
        cursor = start + len(unit)
        units.append((start, cursor))
    spans = []
    for item in issues:
        spans.append(None)
        if not isinstance(item, dict):
            continue
        q = item.get('quote')
        term = item.get('suspect_quote', q)
        if (not isinstance(q, str) or not q or not isinstance(term, str) or not term or term not in q
                or not isinstance(item.get('reason'), str) or not item['reason'].strip()):
            continue
        if 'sentence_id' in item:
            ident = item['sentence_id']
            if type(ident) is int and 0 <= ident < len(units):
                a,b = units[ident]
                if text[a:b] == q:
                    spans[-1] = (a,b)
        else:
            start = text.find(q)
            if start >= 0 and start == text.rfind(q):
                spans[-1] = (start, start + len(q))
    return spans


def windows(rows, issues):
    """Only decode implicated groups. Both widths refer to the same source clock."""
    spans = [span for span in _spans(rows, issues) if span is not None]
    offset = 0
    for i in range(0, len(rows), 3):
        group = rows[i:i+3]
        end = offset + sum(len(c['text']) for c in group)
        if any(offset < b and end > a for a, b in spans):
            yield i
        offset = end


def _bounds(rows, span):
    # Include both complete boundary cues when a sentence straddles a group.
    a,b = span
    offset, first = 0, None
    for i, row in enumerate(rows):
        offset += len(row['text'])
        if first is None and offset > a:
            first = i
        if offset >= b:
            if first//3 == i//3:
                start = 3*(first//3)
                return start, min(start+3, len(rows)), False
            return first, i+1, True
    raise ValueError('Unbound sentence')


def _critical(item):
    q = item['quote']
    term = item.get('suspect_quote',q)
    return (protected(dict(suspect_quote=term,reason=item['reason']))
            or ACTION.search(q) or VALUE.search(q)
            or re.search(r'百分之|千分之|[0-9%％]|毫克|剂量|[买卖]|(?:不|没|无|未|非|禁止|勿|莫)', q)
            or re.search('否定|方向|金额|比例|数字|专有名词|归属|医疗|用量|风险条件|说话人',item['reason']))


def _decode(wav, observations, root):
    import numpy as np
    from sherpa_onnx import OfflineRecognizer
    from number_readback import prepare
    # Only mark complete after both pinned archives have passed verification.
    ready = root/'models-ready'
    if not ready.exists():
        prepare(root)
        ready.touch()
    for name in ('sv', 'para'):
        folder = root/name
        opts = dict(tokens=str(folder/'tokens.txt'), num_threads=4, provider='cpu')
        model_file = str(folder/'model.int8.onnx')
        model = (OfflineRecognizer.from_sense_voice(model=model_file, use_itn=False,
                 language='zh', **opts) if name == 'sv' else
                 OfflineRecognizer.from_paraformer(paraformer=model_file, **opts))
        with wave.open(str(wav)) as raw:
            for row in observations:
                raw.setpos(row['lo'])
                chunk = raw.readframes(row['hi'] - row['lo'])
                row['hash'] = hashlib.sha256(chunk).hexdigest()
                stream = model.create_stream()
                stream.accept_waveform(16000, np.frombuffer(chunk, dtype='<i2').astype(np.float32)/32768)
                model.decode_stream(stream)
                row[name] = stream.result.text
                del stream
        del model


def observe(src, rows, issues, work, sha, release):
    indices = [(i,min(len(rows),i+3),False) for i in windows(rows,issues)]
    spans = _spans(rows,issues)
    for span, item in zip(spans,issues):
        if span is None:
            continue
        bounds = _bounds(rows,span)
        if bounds[2] and bounds not in indices and not _critical(item):
            indices.append(bounds)
    if not indices or len(indices) > 16 or not re.fullmatch('[0-9a-f]{64}', sha or ''):
        raise ValueError('Unbound audio windows')
    evidence = _observe_windows(src, rows, indices, work, sha, release)
    if None in spans:
        return dict(evidence, unresolved_issue_indices=[i for i,s in enumerate(spans) if s is None])
    return evidence


def _file_key(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=1)
def _session(job, src, identity, sha, expected, filters, models):
    """One private temporary PCM per worker. Never persist a review decision."""
    with src.open('rb') as fh:
        if hashlib.file_digest(fh, 'sha256').hexdigest() != sha:
            raise ValueError('Source changed')
    folder = tempfile.TemporaryDirectory(prefix='source-readback-')
    try:
        wav = Path(folder.name)/'source.wav'
        subprocess.run(['ffmpeg','-v','error','-i',str(src),'-vn','-ar','16000',
                        *filters, '-c:a','pcm_s16le',str(wav)], check=True, timeout=180)
        pcm = hashlib.sha256()
        with wave.open(str(wav)) as raw:
            if (raw.getframerate(), raw.getnchannels(), raw.getsampwidth()) != (16000, 1, 2):
                raise ValueError('Invalid audio clock')
            size = raw.getnframes()
            while block := raw.readframes(160000):
                pcm.update(block)
        if pcm.hexdigest() != expected or _file_key(src) != identity:
            raise ValueError('Recognition audio changed')
        return folder, wav, _file_key(wav), size, {}
    except Exception:
        folder.cleanup()
        raise


def _observe_windows(src, rows, indices, work, sha, release):
    from number_readback import MODELS
    chunks = json.loads((work/'asr_raw_chunks.json').read_text())
    digests = {r.get('source_pcm_sha256') for r in chunks}
    if len(digests) != 1 or not next(iter(digests)):
        raise ValueError('No common recognition clock')
    expected = digests.pop()
    src = Path(src).resolve()
    identity = _file_key(src)
    folder, wav, stamp, size, cache = _session(
        work.resolve(), src, identity, sha, expected, tuple(asr_args(policy(sha))),
        tuple(sorted(MODELS.items())))
    if not wav.is_file() or _file_key(wav) != stamp:
        _session.cache_clear()
        raise ValueError('Recognition audio changed')
    observations, missing = [], {}
    for i,end,extra in indices:
        group = rows[i:end]
        for pad in (1, 3):
            lo = max(0, round((group[0]['start'] - pad)*16000))
            hi = min(size, round((group[-1]['end'] + pad)*16000))
            if not 0 <= lo < hi <= size or hi-lo > 45*16000:
                raise ValueError('Invalid time range')
            entry = dict(i=i, lo=lo, hi=hi, pad=pad)
            if extra:
                entry['sentence_end'] = end
            observations.append(entry)
            if (lo,hi) not in cache:
                missing.setdefault((lo,hi), entry)
    if missing:
        release('source_readback')
        _decode(wav, list(missing.values()), Path(folder.name))
        if _file_key(wav) != stamp or _file_key(src) != identity:
            _session.cache_clear()
            raise ValueError('Recognition audio changed')
        for key, row in missing.items():
            values = tuple(row.get(k) for k in ('hash','sv','para'))
            if all(isinstance(v,str) for v in values) and re.fullmatch('[a-f0-9]{64}',values[0]):
                cache[key] = values
    for item in observations:
        evidence = cache.get((item['lo'],item['hi']))
        if evidence:
            item['hash'],item['sv'],item['para'] = evidence
    while len(cache)>512:
        cache.pop(next(iter(cache)))
    return dict(sha=sha, pcm=expected, obs=observations,
                transcript_sha256=text_digest(''.join(c['text'] for c in rows)))


def _speech(text):
    # A recording cannot decide between the two written personal pronouns.
    return re.sub(r'[\W_]', '', text).replace('她', '他')


def _supports(quote, reading):
    q, s = _speech(quote), _speech(reading)
    if len(q) < 8:
        return False
    if s.count(q) == 1:
        return True
    # Permit one extra function word in a single noisy read, never a
    # substitution, omitted source word or change of number/polarity.
    return any(s.count(q[:j]+extra+q[j:]) == 1
               for extra in '啊嗯呃在的' for j in range(2, len(q)-1))


def corroborated(rows, issues, obs):
    """Evidence for another full review, never an override of a negative verdict."""
    spans = _spans(rows, issues)
    if not spans or None in spans:
        return False
    for item, span in zip(issues, spans):
        if _critical(item):
            return False
        q = item['quote']
        i,end,extra = _bounds(rows,span)
        pair = _pair([r for r in obs if r.get('i') == i
                      and r.get('sentence_end') == (end if extra else None)],
                     rows[i:end],round(rows[-1]['end']*16000))
        if not pair:
            return False
        readings = [r[k] for r in pair for k in ('sv','para')]
        if (sum(_speech(s).count(_speech(q)) == 1 for s in readings) < 3
                or not all(_supports(q,s) for s in readings)):
            return False
    return True


def repairs(rows, issues, obs):
    """Keep substitutions confined to a uniquely located disputed quotation."""
    spans = []
    bindings = _spans(rows,issues)
    if None in bindings:
        return rows, []
    for item,(a,_) in zip(issues,bindings):
        q = item['quote']
        term = item.get('suspect_quote',q)
        if _critical(item) or q.count(term) != 1:
            return rows, []
        start = a + q.index(term)
        spans.append((start,start+len(term)))
    if not spans:
        return rows, []
    proposed, changes = correct(rows, [r for r in obs if 'sentence_end' not in r])
    for change in changes:
        i = change['cue_index']
        offset = sum(len(r['text']) for r in rows[:i])
        if not any(a <= offset+change['char_start'] and offset+change['char_end'] <= b
                   for a,b in spans):
            return rows, []
    return proposed, changes


def _unresolved_ambiguity(reason, term):
    """Only reconcile a reported split between two consecutive spoken fragments.

    Both fragments must occur together inside the same flagged restart. This
    predicate never authorizes substitutions or resolves a choice of words.
    """
    if '歧义' not in reason:
        return False
    if reason.count('歧义') != 1 or re.search(
            '改变|相反|缺失|省略|遗漏|不确定|无法判断|含义不同|关键信息|人名|姓名|专有|单位|时间|条件', reason):
        return True
    split = re.search(
        r"""['"“「‘]([一-鿿]{1,4})['"”」’]\s*(?:与|和|或)\s*"""
        r"""['"“「‘]([一-鿿]{1,5})['"”」’](?:之间)?的歧义""", reason)
    if not split:
        return True
    left, right = split.groups()
    if not re.fullmatch(r'(?:啊|嗯|呃|会|就|又|了|呢|也|的)?' + re.escape(left), right):
        return True
    return term.count(left + right) != 1 or bool(re.search(r'[两半勿别莫禁止买卖]', left + right))


def _repeated_phrase(rows, item, span, obs):
    """Two clear verdicts. Verify the completed word and surrounding clause.

    The first attempt at a repeated word may contain a stumble. Do not change
    the original text, supply a new word or reinterpret a substantive dispute.
    """
    from transcript_audit import CRITICAL_TOKEN
    reason, quote = item['reason'], item['quote']
    if (_critical(item) or not re.search('不影响(?:理解|整体理解|核心意思)', reason)
            or not re.search('无需(?:听音|复听|听取音频)', reason)
            or re.search('可能|疑|歧义|歧意|误|不清|不明|错误|混淆|矛盾|风险|否定|专名|实体|歪曲|相反|存争议', reason)):
        return []
    terms = re.findall(r"""['"“「‘]([一-鿿]{2,4})\1['"”」’](?:是|为|属于|存在)?(?:口语)?重复""", reason)
    if len(terms)!=1:
        return []
    word=terms[0]
    if (CRITICAL_TOKEN.search(word) or re.search('买|卖|涨|跌|增|减|风险|药|剂量|禁止|建议|保证|必须|否认|仅限',word)
            or quote.count(word*2)!=1 or quote.count(word)!=2):
        return []
    left,right=map(_speech,quote.split(word*2))
    if min(len(left),len(right))<6:
        return []
    i,end,extra=_bounds(rows,span)
    pair=_pair([r for r in obs if r.get('i')==i
                and r.get('sentence_end')==(end if extra else None)],
               rows[i:end],round(rows[-1]['end']*16000))
    if not pair:
        return []
    # Require the same local audio in both windows from both recognizers.
    readings=[_speech(r[k]) for r in pair for k in ('sv','para')]
    excerpts=[]
    for line in readings:
        if line.count(left)!=1 or line.count(right)!=1:
            return []
        middle=line.split(left)[1].partition(right)
        if not middle[1]:
            return []
        excerpts.append(middle[0])
    if len(set(excerpts))!=1:
        return []
    spoken=excerpts[0].rstrip('嗯呃啊')
    if not spoken.endswith(word):
        return []
    first=spoken[:-len(word)]
    if first!=word:
        if (len(first)!=len(word)+1 or first[0]!=word[0] or first[-1]!=word[-1]
                or not any(first[:j]+first[j+1:]==word for j in range(1,len(first)-1))
                or CRITICAL_TOKEN.search(first) or re.search('买卖|[买卖涨跌增减防禁勿须应别莫]|条件|风险',first)):
            return []
    return [dict(term=word*2,source_context=left+excerpts[0]+right,reads=4,
                 basis='repeated_word_with_clear_completion')]


def confirmed_restarts(rows, proof, audit, obs):
    """Recognize an explicitly non-blocking spoken restart, with no text edit.

    The model's raw verdict, its explanation and the independent review must
    all agree. Require identical, locally anchored speech in all four reads.
    No inference about another word elsewhere in the sentence is authorized.
    """
    from transcript_audit import CRITICAL_TOKEN
    if (not proof or proof.get('model_requires_audio_review') is not False
            or audit.get('passed') is not True or audit.get('verdict') != 'clear'
            or audit.get('issues') != [] or audit.get('minor_issues')
            or audit.get('invalid_issue_evidence') or audit.get('model_verdict') != 'clear'):
        return []
    issues = proof.get('audio_issues')
    spans = _spans(rows, issues)
    if not spans or None in spans or [r['quote'] for r in issues] != proof.get('issues'):
        return []
    if len(issues)==1:
        repetition=_repeated_phrase(rows,issues[0],spans[0],obs)
        if repetition:
            return repetition
    matches = []
    for item,(a,_) in zip(issues,spans):
        reason, quote = item['reason'],item['quote']
        if (not re.search(r'口吃|结巴|复说|口头重复|口语重复|重复发音|重复用词',reason)
                or not re.search(r'不(?:会)?(?:影响|妨碍)(?:整体|核心|实际|原意|语义|观众|正常|对原文的|句意|内容|基本|表达|意思|理解|判断)',reason)
                or protected(dict(suspect_quote=quote,reason=reason))
                or re.search(r'否定|方向|金额|比例|数字|专名|归属|医疗|用量|风险|说话人|矛盾|无法确定',reason)
                or ACTION.search(quote) or VALUE.search(quote)
                or re.search(r'[买卖0-9%％]|百分之|千分之|剂量',quote)):
            return []
        terms = re.findall(r"""['"“「‘]([一-鿿]{2,32})['"”」’]""",reason)
        terms = {s for s in terms if quote.count(s) == 1 and re.search(
            r'([一-鿿]{1,4})(?:啊|嗯|呃|会|就|又|了|呢|也|的)?\1',s)}
        if not terms:
            return []
        term = max(terms,key=len)
        if (CRITICAL_TOKEN.search(term) or any(other not in term for other in terms)
                or _unresolved_ambiguity(reason,term)):
            return []
        pos = quote.index(term)
        i,end,extra = _bounds(rows,(a+pos,a+pos+len(term)))
        pair = _pair([r for r in obs if r.get('i') == i
                      and r.get('sentence_end') == (end if extra else None)],
                     rows[i:end],round(rows[-1]['end']*16000))
        if not pair:
            return []
        local = re.sub(r'[\W_]','',quote[max(0,pos-8):pos+len(term)+8])
        if len(local)<max(9,len(term)+3) or not all(
                re.sub(r'[\W_]','',r[k]).count(local)==1 for r in pair for k in ('sv','para')):
            return []
        matches.append(dict(term=term,source_context=local,reads=4))
    return matches
