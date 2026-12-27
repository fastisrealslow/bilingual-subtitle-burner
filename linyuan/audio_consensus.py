"""Conservative substitutions on existing source character clocks only."""
from copy import deepcopy
import math
import re

# Never infer quantities, trading instructions, attribution or directional changes.
LOCKED = frozenset(
    '零〇一二两三四五六七八九十百千万亿兆半几俩仨多余数倍成元角分厘年月日时秒点'
    '我你您他她它咱俺谁男女爸妈父母夫妻儿姐弟兄妹'
    '买卖购售抛持仓减增清进出换借贷涨跌升降盈亏赚赔损赢输高低贵贱大小长短'
    '无非不没未否莫别勿甭禁忌拒难错对是有能可须应必会敢愿想要让该'
    '涨跌换投撤空抛售建平止追抄转让赢输挣赚付收支取存压赌投融兑'
    '先后早晚前往来今明昨新旧正负快慢好坏上下来去左右加减强弱多少最仅只全更'
)
PROPER = re.compile(
    r'《[^》]*》|[一-鿿]{1,5}(?:先生|女士|老师|董事长|经理|教授|公司|集团|股份|银行|品牌|大学|省|市(?!场)|县)'
    r'|(?:姓|名叫|叫做|我叫|称为|名为)[一-鿿]{1,5}|苹果|小米|华为|腾讯|阿里巴巴|百度|微软|谷歌')
HAN = re.compile('[一-鿿]{1,4}')
PUNCT = re.compile(r'[\s，。！？、；：,.!?;:“”‘’（）()…—]')


def _unique(text, part):
    pos = text.find(part)
    return pos >= 0 and text.find(part, pos + 1) < 0


def _ordinary(text, start, end, replacement):
    """Require positive support for an ordinary lexical repair on both sides."""
    old = text[start:end]
    if LOCKED.intersection(old + replacement) or re.search(
            r'[0-9a-zA-Z零〇一二三四五六七八九十百千万亿两几半]', text[max(0,start-1):end+1]):
        return False
    try:
        import jieba
        import jieba.posseg as pos
        from presentation import PROTECTED
    except ImportError:
        return False
    updated = text[:start] + replacement + text[end:]
    for line in (text, updated):
        if any(m.start() < end and m.end() > start for m in PROPER.finditer(line)):
            return False
        if any(word in line[max(0,start-len(word)+1):end+len(word)-1] for word in PROTECTED):
            return False
        offset = 0
        for word, tag in pos.cut(line):
            stop = offset + len(word)
            if offset < end and stop > start:
                if tag.startswith(('nr', 'ns', 'nt', 'nz', 'j', 'm', 'eng')):
                    return False
                if line == updated:
                    # Reject isolated syllables, names guessed from unknown tokens,
                    # and switches between two already well-formed words.
                    if (len(word) < 2 or tag not in {'n','v','vn','a','ad','an','d','i','l','b'}
                            or not jieba.dt.FREQ.get(word)
                            or jieba.dt.FREQ.get(text[offset:stop], 0) > 0):
                        return False
            offset = stop
        if offset != len(line):
            return False
    return True


def _pair(rows, window, duration):
    if len(rows) != 2 or any(type(r.get('pad')) is not int for r in rows):
        return
    rows = sorted(rows, key=lambda r: r['pad'])
    if [r['pad'] for r in rows] != [1, 3]:
        return
    for r in rows:
        pad = r['pad']
        lo, hi = r.get('lo'), r.get('hi')
        if (type(lo) is not int or type(hi) is not int
                or lo != max(0, round((window[0]['start']-pad)*16000))
                or not round(window[-1]['end']*16000) <= hi <= round((window[-1]['end']+pad)*16000)
                or (hi < round((window[-1]['end']+pad)*16000) and hi < duration)
                or not isinstance(r.get('hash'), str) or not re.fullmatch('[a-f0-9]{64}', r['hash'])
                or any(not isinstance(r.get(k), str) or not r[k].strip() for k in ('sv','para'))):
            return
    inner, outer = rows
    if (inner['hash'] == outer['hash'] or inner['hi'] > outer['hi']
            or (inner['lo'], inner['hi']) == (outer['lo'], outer['hi'])
            or (inner['hi'] < round((window[-1]['end']+1)*16000) and outer['hi'] != inner['hi'])):
        return
    return rows


def _replacement(source, readings, at, width):
    # Both anchors must identify the same occurrence independently in every read.
    for size in range(3, 7):
        if at < size or at + width + size > len(source):
            break
        left = source[at-size:at]
        right = source[at+width:at+width+size]
        if not all(_unique(s, left) and _unique(s, right) for s in [source, *readings]):
            continue
        values = {s[s.index(left)+size:s.index(right)] for s in readings}
        if len(values) != 1:
            return
        new = values.pop()
        if (len(new) == width and HAN.fullmatch(new)
                and new[0] != source[at] and new[-1] != source[at+width-1]):
            return left, new, right
        return


def _proposals(window, rows):
    readings = [PUNCT.sub('', r[k]) for r in rows for k in ('sv','para')]
    source = ''.join(PUNCT.sub('', c['text']) for c in window)
    base = 0
    for n, cue in enumerate(window):
        text = cue['text']
        marks = cue.get('caption_chars') or []
        origin = base
        base += len(PUNCT.sub('', text))
        if (not isinstance(marks, (list, tuple)) or len(marks) != len(text)
                or any(not isinstance(m, (list,tuple)) or len(m)!=3 or m[0]!=ch
                       for m,ch in zip(marks,text))
                or not all(type(v) in (float,int) and math.isfinite(v) for m in marks for v in m[1:])
                or not all(cue['start'] <= a <= b <= cue['end'] for _,a,b in marks)
                or any(a[2] > b[1] for a,b in zip(marks,marks[1:]))):
            continue
        for j in range(len(text)):
            at = origin + len(PUNCT.sub('',text[:j]))
            for width in range(1, min(4, len(text)-j)+1):
                end = j + width
                if not HAN.fullmatch(text[j:end]):
                    break
                found = _replacement(source, readings, at, width)
                if not found:
                    continue
                left, new, right = found
                times = marks[j:end]
                if any(a >= b for _,a,b in times) or not _ordinary(text, j, end, new):
                    continue
                yield n, j, end, left, new, right


def correct(cues, observations):
    """Return independent cues and auditable edits. Ambiguous groups stay intact."""
    out = deepcopy(cues)
    changes = []
    groups = {}
    for row in observations:
        if isinstance(row,dict) and type(row.get('i')) is int:
            groups.setdefault(row['i'], []).append(row)
    for i in range(0,len(cues),3):
        window = cues[i:i+3]
        rows = _pair(groups.get(i, []), window, round(cues[-1]['end']*16000))
        if not rows:
            continue
        proposals = list(_proposals(window, rows))
        # Multiple plausible edits in one short window need independent review.
        if len(proposals) != 1:
            continue
        n, j, end, left, new, right = proposals[0]
        cue = out[i+n]
        original = cue['text']
        marks = list(cue['caption_chars'])
        before = marks[j:end]
        marks[j:end] = [[ch, a, b] for ch, (_, a, b) in zip(new, before)]
        cue.update(text=original[:j]+new+original[end:], caption_chars=marks)
        changes.append(dict(kind='audio_consensus', cue_index=i+n, cue_start=cue['start'],
            start=before[0][1], end=before[-1][2], char_start=j, char_end=end,
            original=original[j:end], display=new, original_text=original, display_text=cue['text'],
            left_anchor=left, right_anchor=right, original_chars=before,
            display_time_interpolated=False, observations=deepcopy(rows)))
    return out, changes
