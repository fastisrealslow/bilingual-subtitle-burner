from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import presentation
from publishing_experiment import title_focus


def test_caption_protection_does_not_change_next_story_subject():
    choice = dict(kind='company_case', subject_quote='您是从什么时候开始关注贵州茅台这家企业的？',
                  event_quote='', detail_quote='')
    before = title_focus(choice)['subjects']
    assert before
    line = '贵州茅台的买入系统'
    words = [line[a:b] for a, b in presentation.word_spans(line)]
    assert '贵州茅台' in words and '买入系统' in words
    assert title_focus(choice)['subjects'] == before
