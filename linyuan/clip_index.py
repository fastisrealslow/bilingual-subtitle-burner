"""Build viewer bookmarks from the final, hash-checked ASS tracks at upload."""
import math
import re
from pathlib import Path

import editorial_policy as editorial


# Only noun phrases. Never reconstruct a claim by cutting a sentence.
_TERMS = set(editorial._CLIP_TERMS) | set("""
投资逻辑 投资组合 投资技巧 投资经验 投资机会 投资风险 资产配置
资产的韧性 风险控制 安全边际 高仓位 低仓位 持有时间 长期持有
红利股 成长股 大牛市 成长性 经济形势 负债率 消费类公司 现金流量
资产负债率 经营成本 商业模式 生意模式 市场份额 股东回报 净资产收益率
黄金 巴菲特 标普五百 黄金价格 股价 股市 股息 复利 回撤 通胀
调味品行业 调味品市场 调味品 大消费 消费品 医药行业 医药集采
集采 消费量 胰岛素用量 中药原料 牛黄 芯片 保险公司 保险业
房地产企业 房子的价值 供求关系 出生率 四合院 房价 房租
汽车保有量 汽车 轨道交通 高铁 终端需求 新能源汽车 电动汽车
科技股 半导体 竞争优势 行业前景 行业发展 公司治理 盈利能力
""".split())
_TOPIC = re.compile('|'.join(sorted(_TERMS, key=lambda x: (-len(x), x))))
_CLOCK = re.compile(r'([0-9]):([0-5][0-9]):([0-5][0-9])\.([0-9]{2})')
_MARK = re.compile(r'([0-9]{2}):([0-5][0-9]) +([一-龥a-zA-Z0-9]{1,16})')


def _seconds(value):
    match = _CLOCK.fullmatch(value)
    if not match:
        raise ValueError
    h, m, s, cs = map(int, match.groups())
    return 3600*h + 60*m + s + cs/100


def _timeline(part, directory, duration):
    names = part['subtitle_files']
    if not isinstance(names, list) or not names or len(set(names)) != len(names):
        raise ValueError
    lengths = [duration]
    if len(names) > 1:
        # Each concatenated section has a local clock starting at zero.
        lengths = [float(s['end']) - float(s['start']) for s in part['segments']]
        if (len(lengths) != len(names) or abs(sum(lengths) - duration) > .5
                or not all(math.isfinite(n) and n > 0 for n in lengths)):
            raise ValueError
    base = Path(directory).resolve()
    rows = []
    offset = 0
    for name, length in zip(names, lengths):
        if not isinstance(name, str) or Path(name).name != name or not name.endswith('.ass'):
            raise ValueError
        path = (base / name).resolve()
        if path.parent != base:
            raise ValueError
        last = 0
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if not line.startswith('Dialogue:'):
                continue
            fields = line.split(',', 9)
            text = editorial.ass_dialogue_text(line)
            start, end = map(_seconds, fields[1:3])
            if not text or not last <= start < end <= length + .1 or offset + end > duration + .1:
                raise ValueError
            rows.append((round(offset + start, 3), round(offset + end, 3), text))
            last = end
        if not last:
            raise ValueError
        offset += length
    if editorial.text_digest(''.join(r[2] for r in rows)) != part['subtitle_text_sha256']:
        raise ValueError
    return rows


def _existing(desc, duration):
    """Leave the original copy untouched, even for ambiguous time lists."""
    lines = desc.strip().splitlines()
    positions = [i for i, s in enumerate(lines) if re.match(r'^\s*\d+[:：]\d', s)]
    if not positions:
        return None
    if positions[-1] - positions[0] + 1 != len(positions) or len(positions) < 2:
        return []
    marks = []
    for i in positions:
        match = _MARK.fullmatch(lines[i].strip())
        if not match:
            return []
        m, s, label = match.groups()
        start = 60*int(m) + int(s)
        if start and not marks:
            marks.append((0, '开场'))
        if marks and start - marks[-1][0] < (1 if len(marks) == 1 else 5):
            return []
        marks.append((start, label))
    if (len(marks) > 10 or duration - marks[-1][0] < 5
            or len({label for _, label in marks}) != len(marks)):
        return []
    return marks


# Short local combinations retain the question/contrast without answering it.
_CONTEXT = (
    (r'投资.{0,5}调整[？?]', '投资调整'),
    (r'行业.{0,9}(?:还是可以|糟糕)', '行业评价'),
    (r'中药原料.{0,4}牛黄', '中药原料牛黄'),
    (r'价格.{0,8}短缺', '价格与短缺'),
    (r'医药.{0,4}集采', '医药集采'),
    (r'保险.{0,12}医药|医药.{0,12}保险', '保险与医药的比较'),
    (r'消费类公司.{0,5}负债率', '消费类公司的负债率'),
    (r'红利股.{0,5}成长股', '红利股和成长股'),
    (r'轨道交通.{0,10}高铁', '轨道交通与高铁'),
    (r'买汽车.{0,6}欲望', '购车意愿'),
    (r'香港.{0,16}房子', '香港的房子'),
    (r'房子.{0,8}电视机', '房子与电视机的类比'),
    (r'标普五百.{0,9}统计|统计.{0,10}标普五百', '与标普五百比较'),
    (r'大消费.{0,15}买', '大消费的买入时机'),
)


def _anchors(rows, title):
    for i, (start, _, text) in enumerate(rows):
        context = ''.join(r[2] for r in rows[i:i+4] if r[0] - start < 9)
        for pattern, label in _CONTEXT:
            hit = re.search(pattern, context)
            if hit and hit.start() < len(text):
                yield int(start), label, 9
        # A noun can wrap over a caption boundary. Anchor it to its first cue.
        following = rows[i+1][2] if i+1 < len(rows) and rows[i+1][0] - rows[i][1] < .5 else ''
        for hit in _TOPIC.finditer(text + following):
            if hit.start() >= len(text):
                break
            label = hit.group()
            score = min(5, len(label)) + 2*(label in title)
            if i and (rows[i-1][2].endswith(('？','。','！')) or start - rows[i-1][1] > .5):
                score += 1
            yield int(start), label, score
        # Discourse cues also work for interviews outside the finance glossary.
        if re.match(r'(?:原因是|是因为|因为|主要原因|为什么呢)', text):
            yield int(start), '原因分析', 1
        if re.match(r'(?:再补充|我补充|还有一点|另外一点)', text):
            yield int(start), '补充说明', 1
        if re.match(r'(?:下一位|我想问|请问|您怎么看|能否请)', text):
            yield int(start), '现场提问', 1
        if text.endswith('？') and not text.endswith(('是吧？', '对吧？')) and i+1 < len(rows):
            yield int(rows[i+1][0]), '问题回应', 1
        if re.match(r'(?:比如说|举个例子|打个比方|举个例)', text):
            yield int(start), '举例说明', 1
        if re.match(r'(?:总结一下|总结起来|总的来说|归根到底)', text):
            yield int(start), '观点小结', 1


# Short answers may have one subject throughout. Label a different, audible
# aspect of that subject only when the primary timeline found no second topic.
_ASPECTS = (
    (r'卖掉|卖出|我就卖|减仓|清仓|出手|卖了|抛掉', '卖出时机'),
    (r'买入|买进|我就买|加仓|买了|建仓', '买入时机'),
    (r'赚了?|亏了?|收益|回报|盈利|获利|赔了', '盈亏'),
    (r'预测|预期|预计|估计|预判', '预期判断'),
    (r'投资组合|组合|持仓|分散|重仓', '持仓组合'),
    (r'上涨|下跌|暴涨|暴跌|涨多|跌多|涨了|跌了|大起大落|波动|翻[几一二三四五六七八九十百]+倍|涨.{0,3}倍', '涨跌幅度'),
    (r'市场规律|有规律|周期|规律性', '市场规律'),
    (r'价格|便宜|卖得?贵|很贵|还贵|贵得|提价|涨价|定价|降价', '价格'),
    (r'竞争力|好公司|好企业|企业经营|公司经营|经营情况', '企业经营'),
    (r'产品质量|产品|质量|品质|品牌', '产品'),
    (r'客户|消费者|用户|需求|销量', '市场需求'),
    (r'为什么|根本原因|原因是|道理是|理由是', '原因分析'),
    (r'常识|原则|标准|依据|经验|逻辑|我的判断', '判断依据'),
    (r'举例|比方|比如|举个例子', '举例说明'),
    (r'但是|不过|反过来|另一方面|相反', '另一面'),
    (r'所以说|由此可见|总结|总而言之', '小结'),
)


def _aspect_pair(rows, duration, opening):
    options = []
    for i, (start, end, text) in enumerate(rows):
        following = rows[i+1][2] if i+1 < len(rows) and rows[i+1][0] - end < .5 else ''
        for pattern, label in _ASPECTS:
            hit = re.search(pattern, text + following)
            if hit and hit.start() < len(text):
                options.append((int(start), label))
    if opening == '开场':
        opening = next((label for s, label in options if s < 5), opening)
    candidates = [(t, label) for t, label in options
                  if label != opening and 6 <= t <= duration-6]
    if not candidates:
        return []
    point = min(candidates, key=lambda item: abs(item[0] - duration/2))
    return [(0, opening), point]


def _select(rows, duration, title):
    candidates = list(_anchors(rows, title))
    limit = min(8, 2 + int(duration // 50))
    gap = max(6, int(duration / (limit * 2)))
    opening = [(score, -s, label) for s, label, score in candidates
               if s < min(gap, 10) and (score > 1 or label == '现场提问')]
    selected = [(0, max(opening)[2] if opening else '开场')]
    while len(selected) < limit:
        options = []
        for s, label, score in candidates:
            distance = min(abs(s-t) for t, _ in selected)
            if distance < gap or duration - s < 6:
                continue
            if any(label == old or (min(len(old), len(label)) >= 3 and
                                    (label in old or old in label)) for _, old in selected):
                continue
            # Prefer specific topics, spreading equally good ones over the clip.
            weight = score + 2 * min(distance, duration-s) / (duration / limit)
            options.append((weight, -s, label))
        if not options:
            break
        _, neg, label = max(options)
        selected.append((-neg, label))
    if len(selected) >= 2:
        return sorted(selected)
    return _aspect_pair(rows, duration, selected[0][1])


def _dialogue_marks(part, rows, duration, topics):
    """Use the production cut's relative response time, never a source timestamp."""
    proof = part.get('field_dialogue')
    source = part.get('source_sha256')
    if (part.get('column') != 'field-dialogue-v1' or not isinstance(proof, dict)
            or type(proof.get('version')) is not int or proof['version'] != 1
            or not isinstance(source, str) or not re.fullmatch(r'[a-fA-F0-9]{64}', source)
            or proof.get('source_sha256') != source):
        return topics
    answer = proof.get('answer_sec')
    # The player uses whole seconds. Never move a boundary to make it eligible.
    if (type(answer) not in (int, float) or not 1 <= answer < duration
            or duration - int(answer) < 5 or not rows[0][0] < answer < rows[-1][1]):
        return topics
    label = '林园回应' if part.get('speaker') == '林园' else '问题回应'
    marks = [(0, '现场提问'), (int(answer), label)]
    for start, topic in topics:
        if (start - marks[-1][0] >= 5 and duration - start >= 5
                and topic not in {'现场提问', '问题回应', '林园回应', '开场'}):
            marks.append((start, topic))
    return marks


def build(desc, title, part, directory):
    """Return upload description and zero-based marks, or preserve copy on failure."""
    try:
        duration = float(part['duration_sec'])
        if not 20 <= duration <= 5400 or not isinstance(desc, str):
            return desc, []
        rows = _timeline(part, directory, duration)
        marks = _existing(desc, duration)
        if marks is None:
            topics = _select(rows, duration, title or '')
            marks = _dialogue_marks(part, rows, duration, topics)
            if not marks:
                return desc, []
            block = '\n'.join(f'{t//60:02}:{t%60:02}  {label}' for t, label in marks)
            topic = re.match(r'#[^#\n]{1,40}#(?:\r?\n|$)', desc)
            prefix = topic[0].rstrip() if topic else ''
            body = desc[topic.end():] if topic else desc
            result = '\n\n'.join(s for s in (prefix, block, body) if s)
            if len(result.encode('utf-8')) > 1800:
                return desc, []
            desc = result
        return desc, [{'from': t, 'content': label} for t, label in marks]
    except (OSError, ValueError, OverflowError, RuntimeError, TypeError, KeyError, AttributeError):
        return desc, []
