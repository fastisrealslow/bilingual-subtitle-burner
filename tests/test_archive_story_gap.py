from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import archive_story_gap as gap
from produce_cn import transcript_ngram_fingerprints


@pytest.fixture
def sample(monkeypatch):
    monkeypatch.setattr(gap.editorial, 'MIN_SECONDS', 20)
    cues = [dict(start=60+8*i, end=67.5+8*i, text=text) for i, text in enumerate([
        '那时候我跟着妈妈去商店买了一块手表。',
        '我记得上午去看了半天，下午又去了一趟。',
        '售货员把表放到柜台上，我盯着那根小小的秒针看了很久。'])]
    url = 'https://m.weibo.cn/detail/1234567'
    source = dict(passed=True, source_sha256='a'*64, duration_sec=1800, source_url=url)
    selection = dict(requested_profile=gap.story.TREATMENT, transcript_sha256=gap.story.digest(cues),
                     candidates=[], selected=[], calls=[], rejected=[], unresolved=[])
    report = dict(cues=deepcopy(cues), story_selection=selection,
                  batch_report=dict(slug='ly-origin', source_context=deepcopy(source)))
    state = dict(published={'older':dict(bvid='BV1234567890', source_url='https://m.weibo.cn/detail/1')})
    return dict(cues=cues, reports=[report], source=source, url=url,
                state=state, inventory=dict(artifacts=[]))


def budget(sample):
    review = sample['reports'][0]['story_selection']
    review['candidates'] = [dict(start=0, end=2, selection_method='source_question_answer_v2',
                                 story_selection={'kind':'personal_story'}, title='old title')]
    review['unresolved'] = [dict(index=0, error='selection_budget_exhausted')]
    return review


def test_recovers_only_a_proposal_without_editing_the_archive(sample):
    initial = deepcopy(sample)
    event, = gap.proposals(**sample)
    assert (event['gap_origin'], event['gap_index'], event['start'], event['end']) == ('event', None, 0, 2)
    assert sample == initial
    budget(sample)
    candidate, = gap.proposals(**sample)
    assert candidate['gap_origin'] == 'budget' and candidate['gap_index'] == 0
    assert 'story_selection' not in candidate and 'title' not in candidate


@pytest.mark.parametrize('block', ['attempt','call','rejected','other_issue','published','stock',
                                   'other_mother','missing_history','different_cues','no_evidence',
                                   'changed_url','malformed_index','mirrored_text','stock_text'])
def test_blocks_ambiguous_or_consumed_ranges(sample, block):
    review = budget(sample)
    old = dict(source_sha256='a'*64, source_segments=[dict(start=76,end=95)], bvid='BV1234567890')
    text = ''.join(row['text'] for row in sample['cues'])
    fp = dict(transcript_ngrams=transcript_ngram_fingerprints(text))
    if block == 'attempt':
        second = deepcopy(sample['reports'][0])
        second['cues'] = [dict(start=72,end=95,text='不同转写，同一时段。')]
        second['story_selection'].update(candidates=[], selected=[dict(start=0,end=0)], unresolved=[])
        sample['reports'].append(second)
    if block == 'call': review['calls'] = [dict(indices=[0])]
    if block == 'rejected': review['rejected'] = [dict(index=0)]
    if block == 'other_issue': review['unresolved'][0]['error'] = 'no_grounded_story'
    if block == 'published': sample['state']['published']['older'] = old
    if block == 'stock': sample['inventory']['artifacts'] = [dict(parts=[dict(old,status='verified',segments=old['source_segments'])])]
    if block == 'other_mother': sample['source']['source_sha256'] = 'b'*64
    if block == 'missing_history': sample['state']['published'] = {}
    if block == 'different_cues': sample['reports'][0]['cues'][0]['text'] = '不同的原文'
    if block == 'no_evidence':
        for c in sample['cues']: c['text'] = '我们今天讨论经济发展趋势。'
        sample['reports'][0]['cues'] = sample['cues']
        review['transcript_sha256'] = gap.story.digest(sample['cues'])
    if block == 'changed_url': sample['url'] += '1'
    if block == 'malformed_index': review['candidates'][0]['start'] = -1
    if block == 'mirrored_text': sample['state']['published']['older']['fingerprints'] = fp
    if block == 'stock_text': sample['inventory']['artifacts'] = [dict(parts=[dict(status='verified',fingerprints=fp)])]
    assert gap.proposals(**sample) == []


def test_missing_failed_sibling_is_not_clearance_to_repeat(sample):
    sample['state']['dispatched'] = [dict(slug='later', failed=True,
        editorial_profile=gap.story.TREATMENT, experiment_mother_sha256=sample['source']['source_sha256'])]
    assert gap.proposals(**sample) == []
    sibling = deepcopy(sample['reports'][0])
    sibling['batch_report']['slug'] = 'later'
    sample['reports'].append(sibling)
    assert len(gap.proposals(**sample)) == 1


def test_dated_recollection_after_previous_candidates_keeps_measured_sentence_edges(sample):
    cues = [dict(start=i*8, end=i*8+7.5, text=text) for i,text in enumerate([
        '上周我们讨论的是长期持有。', '我昨天接到老同事打电话，问起原来那家公司的变化。',
        '我打开去年保存的笔记本，找到当时记录的数字。',
        '我把其中的两个数字读给他听，终于明白了差别。'])]
    sample['cues'] = cues
    report = sample['reports'][0]
    report['cues'] = deepcopy(cues)
    report['story_selection'].update(transcript_sha256=gap.story.digest(cues),
                                     candidates=[dict(start=0,end=0)])
    item, = gap.proposals(**sample)
    assert (item['gap_origin'],item['start'],item['end']) == ('event',1,3)
    report['story_selection']['selected'] = [dict(start=2,end=3)]
    assert gap.proposals(**sample) == []


def test_missing_ranges_for_a_known_mother_block_all_reuse(sample):
    sample['state']['published']['older']['source_sha256'] = sample['source']['source_sha256']
    assert gap.proposals(**sample) == []


def test_informal_question_retains_the_followup_and_stops_before_the_next_question(sample):
    cues = [dict(start=i*6, end=i*6+5.5, text=text) for i,text in enumerate([
        '你最开始买股票是什么时候？', '我记得那年夏天，我拿了三千块钱去银行。',
        '后来呢？', '到秋天我才买到第一笔股票。', '我至今还留着那张收据。',
        '你后来又是怎么决定卖掉的？'])]
    sample['cues'] = cues
    report = sample['reports'][0]
    report['cues'] = deepcopy(cues)
    report['story_selection']['transcript_sha256'] = gap.story.digest(cues)
    item, = gap.proposals(**sample)
    assert item['selection_method'] == 'source_question_answer_v2'
    assert (item['start'], item['end'], item['gap_origin'], item['gap_index']) == (0,4,'event',None)
    report['story_selection']['candidates'] = [dict(start=1, end=4)]
    assert gap.proposals(**sample) == []


def test_hypothetical_question_does_not_create_a_past_event():
    cues = [dict(start=i*9, end=i*9+8, text=t) for i,t in enumerate([
        '你最开始如果买股票会怎么做？','我记得那年春天我买了一家公司的股票。','我把收据夹在书里。'])]
    assert list(gap._early_questions(cues)) == []


def test_neighboring_sentences_recall_an_encounter_but_not_a_prediction(sample):
    cues = sample["cues"]
    def check(lines):
        for cue, text in zip(cues, lines):
            cue["text"] = text
        report = sample["reports"][0]
        report["cues"] = deepcopy(cues)
        report["story_selection"]["transcript_sha256"] = gap.story.digest(cues)
        return gap.proposals(**sample)

    lines = ["那年夏天有三位客户来重庆。", "我们接待了他们。", "我跟他们说了组合里的每一家公司。"]
    assert [(p["start"], p["end"]) for p in check(lines)] == [(0, 2)]
    assert not check([lines[0], "如果我们接待了他们。", lines[2]])
    assert not check([lines[0], "主持人请问您接待了他们吗？", lines[2]])
    assert not check([lines[0], lines[1], "我再举个例子，比如说。"])
    assert not check(["过去几年行情不错。", "我看过去市场的表现。", "今年有五家公司涨了。"])
    sample["reports"][0]["story_selection"]["selected"] = [dict(start=1, end=1)]
    assert not check(lines)
