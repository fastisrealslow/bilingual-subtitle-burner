"""Display-only editing approved with the 2026-09-10 six-minute preview.

Never correct an ASR hypothesis by guessing. Preserve raw evidence, character
times, negation, quantities and names; log every conservative disfluency edit.
"""
import hashlib
import json
import math
import re

LEGACY_VERSION = 2026091301
SEPT23_VERSION = 2026092301
PREVIOUS_VERSION = 2026092401
OCT7_VERSION = 2026100701
OCT8_VERSION = 2026100801
OCT9_VERSION = 2026100901
VERSION = 2026102401
SUPPORTED_VERSIONS = (LEGACY_VERSION, SEPT23_VERSION, PREVIOUS_VERSION, OCT7_VERSION, OCT8_VERSION, OCT9_VERSION, VERSION)
MAX_SECONDS = 6.0
TARGET_SECONDS = 3.5

# An explicit vocabulary, not a generic repeated-character deletion regex:
# 看看、人人、越来越、不是不是 and repeated amounts must survive.
STUTTERS = ('我们', '你们', '他们', '这个', '那个', '那么', '就是', '然后', '其实', '好的',
            '我', '你', '您', '他', '她', '它', '去', '就', '都',
            '科室', '持有', '它的')
PUNCTUATION = '，。！？；：、,.!?;:'


def clean_entries(entries, *, policy_version=VERSION):
    if type(policy_version) is not int or policy_version not in SUPPORTED_VERSIONS:
        raise ValueError('未知字幕编辑规则版本')
    atoms = []
    point_anchors = []
    for i, entry in enumerate(entries):
        text = entry.get('zh', '')
        a, b = float(entry['start_sec']), float(entry['end_sec'])
        original_end = b
        if not math.isfinite(a + b) or b < a:
            raise ValueError('字幕原始时间无效')
        if i + 1 < len(entries):
            following = float(entries[i + 1]['start_sec'])
            if not math.isfinite(following):
                raise ValueError('字幕原始时间无效')
            b = min(b, following)
        if text and (b < a or b == a and original_end > a):
            raise ValueError('字幕时间重叠到零长度')
        if text and b == a:
            # Qwen's validated forced alignment permits point timestamps. Keep
            # them verbatim; the existing >=.8s screen planner must join them
            # to surrounding speech. Never invent a duration or drop a word.
            point_anchors.append(dict(entry=i, time=a, text=text))
        if policy_version >= OCT8_VERSION and entry.get('caption_chars') is not None:
            from caption_lines import character_anchors
            atoms.extend((*atom,i) for atom in character_anchors(entry))
        else:
            for j, char in enumerate(text):
                atoms.append((char, a + (b-a)*j/len(text), a + (b-a)*(j+1)/len(text), i))
    original = ''.join(x[0] for x in atoms)
    if atoms and atoms[-1][2] <= atoms[0][1]:
        raise ValueError('字幕时间轴没有可显示的正时长')
    keep = [True] * len(atoms)
    edits = []

    def remove(a, b, reason):
        # Never collapse repetitions across real pauses or speaker turns.
        if any(atoms[k+1][1]-atoms[k][2] > .6 for k in range(a, b-1)):
            return
        if not all(keep[a:b]):
            return
        keep[a:b] = [False] * (b-a)
        edits.append(dict(start=atoms[a][1], end=atoms[b-1][2],
                          removed=original[a:b], reason=reason))

    if policy_version >= OCT9_VERSION:
        # Display-only: remove repeated hesitation clusters, not affirmative
        # replies (嗯/嗯嗯), questions (啊？), lexical 呃逆 or words/numbers.
        # Preserve every surviving character's original anchor and raw ASR.
        for m in re.finditer(
                r'(?:^|[，。！？；：、,.!;:])'
                r'([嗯啊呃](?:[，、, ]*[嗯啊呃])+[，、, ]*)'
                r'(?=[\u4e00-\u9fffA-Za-z0-9])', original):
            if original[m.end():m.end()+1] not in {'逆','哼'}:
                remove(*m.span(1), 'repeated_hesitation')
        # A single leading filler is removable only before an explicit
        # continuation; do not erase a standalone yes/no answer.
        for m in re.finditer(
                r'(?:^|[，。！？；：、,.!;:])([嗯啊呃][，、, ]+)'
                r'(?=股|企业|公司|投资|医药|消费|科技|市场|因为|所以|如果|我们|我|这)', original):
            remove(*m.span(1), 'opening_hesitation')

    # Fillers only at a clause opening before a clear continuation. An isolated
    # 嗯 (an affirmative answer), monetary 额 and lexical 那么 are not removed.
    for m in re.finditer(r'(?:^|[，。！？；：、])([啊呃嗯]+[，、]?)(?=那么|这个|那个|我|你|他|它)', original):
        remove(*m.span(1), 'opening_filler')
    # Exact lexical restarts observed in source17 and source8. Do not add
    # negatives (没有没有) or repeated claims (赚了钱): those may be emphasis.
    stutters = STUTTERS + (('光伏', '所以') if policy_version >= SEPT23_VERSION else ())
    for word in stutters:
        for m in re.finditer(r'(?<![A-Za-z0-9])(?:'+re.escape(word)+r')(?:[，、,]?'+re.escape(word)+r'){1,}', original):
            # Reject a time gap between the deleted words and the kept copy too.
            pause_limit = (3 if word in {'我们','你们','他们','这个','那个','那么','就是','我','你','他','它','去','就','都'}
                           and not re.search('[，、,]', m.group()) else .6)
            if any(atoms[k+1][1]-atoms[k][2] > pause_limit for k in range(m.start(),m.end()-1)):
                continue
            remove(m.start(), m.end()-len(word), 'stutter')
    # Verified display defects in the September 12 deliveries. These are
    # lexical restarts, not a blanket doubled-character regex (涨涨跌跌 stays).
    lexical_restarts = (('医医疗', '医疗'), ('林林总', '林总'),
                         ('眼眼科', '眼科'), ('中中药', '中药'),
                         ('这这个', '这个'), ('大大户', '大户'),
                         ('不不会', '不会'), ('考虑虑', '考虑'),
                         ('人人口', '人口'), ('空空档期', '空档期'),
                         ('做做买卖', '做买卖'))
    # Source32 actual output: partial-word restarts, not repeated opinions.
    # Keep the earlier policies reproducible for already rendered subtitles.
    if policy_version >= OCT7_VERSION:
        lexical_restarts += (('垄垄断', '垄断'), ('虽虽然', '虽然'))
    for wrong, right in lexical_restarts:
        for m in re.finditer(re.escape(wrong), original):
            if any(atoms[k+1][1]-atoms[k][2] > .6 for k in range(m.start(),m.end()-1)):
                continue
            if wrong == '考虑虑':
                remove(m.end()-1, m.end(), 'lexical_restart')
            else:
                remove(m.start(), m.start()+len(wrong)-len(right), 'lexical_restart')
    for m in re.finditer(r'(?<=越做)(越{2,})(?=大)',original):
        remove(m.start(1),m.end(1)-1,'lexical_restart')
    # 呃 is hesitation here; exclude lexical 呃逆. Do not erase short answers,
    # questions (啊？), laughter within words, or lexical 哈 (哈尔滨).
    for m in re.finditer(r'呃+[，、]?(?=[\u4e00-\u9fff])', original):
        if original[m.end():m.end()+1] != '逆':
            remove(m.start(), m.end(), 'hesitation')
    for pattern in (r'(?<=科室)(在)(?=在您)', r'(?<=以后)(有)(?=有一些)',
                    r'(就是)(?=您[您，、]?(?:您)?刚才说)',
                    r'(那么就是)(?=从您)', r'(?<=从您)(的这个)(?=呃?对)',
                    r'^([啊]+[，、]?)(?=很高兴|今天|那么|我|您)',
                    r'(?<=来看)(哈)(?=[，。！？；]|$)',
                    r'(哈{2,}[，、]?)(?=哎|林总|袁总|您好)'):
        for m in re.finditer(pattern, original):
            remove(*m.span(1), 'nonverbal_padding')

    # Bounded verbal padding around a preserved, explicit predicate. Do not
    # delete demonstratives or conjunctions globally (e.g. 如果...那么...).
    for pattern in (
        r'(那么)(?=我(?:我)?主要|我(?:我)?对|具体到|好的企业|我们总结|我们看到)',
        r'我主要(是)(?=还是|从)',
        r'我对(这个)(?=价值投资)',
        r'从(这个)(?=行业)',
        r'(是吧)(?=[，。！？；])',
        r'(啊|呃)(?=[，。；])',
    ):
        for m in re.finditer(pattern, original):
            # A spoken confirmation question carries meaning. Deleting only
            # 是吧 from “平常心了，是吧？” leaves “平常心了，？” and moves
            # its question mark onto a different predicate. Keep its original
            # words and clocks; hesitation/stutter cleanup still applies.
            if (policy_version >= VERSION and m.group(1)=='是吧'
                    and (m.start(1)==0 or original[m.start(1)-1] in PUNCTUATION)
                    and original[m.end(1):m.end(1)+1] in {'？','?'}):
                continue
            # A preceding condition makes 那么 semantically significant.
            if original[m.start(1):m.end(1)] == '那么' and re.search(
                    r'如果|假如|只要|只有|既然|除非', original[max(0,m.start()-60):m.start()]):
                continue
            remove(*m.span(1), 'verbal_padding')

    # This exact restart occurs in the accepted source. Do not generalize to
    # X的X: 朋友的朋友 and similar possessive phrases carry distinct meaning.
    for m in re.finditer('行业的行业', original):
        remove(m.start(), m.start()+3, 'restarted_industry_phrase')

    by_entry=[[] for _ in entries]
    for n,atom in enumerate(atoms):
        if keep[n]:by_entry[atom[3]].append(atom[:3])
    result=[]
    for i, entry in enumerate(entries):
        selected=by_entry[i]
        if not selected:
            continue
        item=dict(entry, zh=''.join(x[0] for x in selected),
                  caption_chars=selected)
        result.append(item)
    cleaned=''.join(e['zh'] for e in result)
    counts={}
    for edit in edits:counts[edit['reason']]=counts.get(edit['reason'],0)+1
    proof=dict(version=policy_version, edit_counts=counts, raw_text=original, display_text=cleaned, edits=edits,
               replay_version=1,
               raw_entries=[{k:e[k] for k in ('start_sec','end_sec','zh','caption_chars')
                             if k in e and (k!='caption_chars' or policy_version>=OCT8_VERSION)} for e in entries],
               point_anchors=point_anchors,
               raw_sha256=hashlib.sha256(original.encode()).hexdigest(),
               display_sha256=hashlib.sha256(cleaned.encode()).hexdigest(),
               policy='conservative_deletions_only', asr_corrections='source_verified_only')
    from caption_lines import source_clock_proof
    clock_proof=source_clock_proof(proof['raw_entries'])
    if clock_proof:proof['source_clock_proof']=clock_proof
    return result, proof


def write_edit_proof(path, proof):
    path.write_text(json.dumps(proof, ensure_ascii=False, indent=2), encoding='utf-8')


def replay_edit_proof(proof):
    """Reproduce every display edit; a claimed raw/display text pair is insufficient."""
    if (not isinstance(proof,dict) or proof.get('replay_version')!=1
            or type(proof.get('version')) is not int
            or proof.get('version') not in SUPPORTED_VERSIONS
            or not isinstance(proof.get('raw_entries'),list)
            or not proof['raw_entries']):
        raise ValueError('字幕编辑证明缺少可重放的原始条目')
    _, expected=clean_entries(proof['raw_entries'], policy_version=proof['version'])
    for key in ('raw_text','display_text','edits','raw_sha256','display_sha256',
                'policy','asr_corrections','point_anchors','source_clock_proof'):
        if proof.get(key)!=expected.get(key):
            raise ValueError('字幕编辑不能按保守规则重放：'+key)
    return expected['raw_text'],expected['display_text']


def display_payload_text(text):
    """Compare displayed words after the existing Chinese separator layout.

    The caption planner omits Chinese commas/periods between visual groups.
    Keep question/exclamation marks, decimals, signs and every spoken character;
    this is not a general punctuation or alphanumeric-only normalization.
    """
    return re.sub(r'[\s，。；：、]','',text)


def ass_font_size(glyph_px, font_name):
    # libass uses the hhea ascent/descent, not the em-square. Noto CJK's 1448
    # units per 1000 em made the old "48px" captions only ~33 visible pixels.
    factor = 1.448 if 'Noto Sans CJK' in font_name or font_name == 'Noto Sans SC' else 1.0
    return round(glyph_px * factor)
