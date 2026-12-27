"""Offline, synthetic windows. No recordings or model downloads required."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
from audio_consensus import correct


def cue(text, start):
    return dict(start=start, end=start+len(text)*.125, text=text,
                caption_chars=[[ch,start+j*.125,start+(j+1)*.125] for j,ch in enumerate(text)])


def sample(old='方发', new='方法'):
    cues = [cue('今天我们讨论，', 4),cue('我们觉得'+old+'值得大家学习。', 6),cue('这是很重要的。', 11)]
    read = ''.join(r['text'] for r in cues).replace(old,new).replace('。','')
    return cues, [dict(i=0, lo=(4-pad)*16000, hi=round((cues[-1]['end']+pad)*16000),
                       pad=pad, sv=read, para=read.replace('，',''), hash=str(pad)*64)
                  for pad in (1,3)]


class ConsensusTests(unittest.TestCase):
    def test_clock_provenance_and_immutability(self):
        cues, rows = sample()
        saved = deepcopy((cues, rows))
        revised, changes = correct(cues, rows[::-1])
        self.assertEqual(saved, (cues,rows))
        self.assertEqual(revised[1]['text'], '我们觉得方法值得大家学习。')
        self.assertEqual(''.join(m[0] for m in revised[1]['caption_chars']),revised[1]['text'])
        self.assertEqual([m[1:] for m in cues[1]['caption_chars']],
                         [m[1:] for m in revised[1]['caption_chars']])
        change, = changes
        self.assertEqual((change['original'],change['display']),('发','法'))
        self.assertEqual(change['observations'],rows)
        self.assertEqual(change['original_chars'], cues[1]['caption_chars'][5:6])
        self.assertFalse(change['display_time_interpolated'])
        revised[0]['caption_chars'].clear()
        change['observations'][0].clear()
        self.assertEqual(saved,(cues,rows))

    def unchanged(self, cues, rows):
        self.assertEqual(correct(cues,rows),(cues,[]))

    def test_one_dissent_or_ambiguous_anchor(self):
        for key in ('sv','para'):
            for n in (0,1):
                cues, rows = sample()
                rows[n][key] = rows[n][key].replace('方法','方发')
                self.unchanged(cues,rows)
        cues, rows = sample()
        rows[0]['sv'] *= 2
        self.unchanged(cues,rows)

    def test_window_identity(self):
        cues, rows = sample()
        for patch in [dict(pad=3),dict(lo=12),dict(hi=1),dict(hash='3'*64),
                      dict(hash='x'*64),dict(i=1),dict(sv='')]:
            self.unchanged(cues,[{**rows[0],**patch},rows[1]])
        self.unchanged(cues,rows[:1])
        self.unchanged(cues,rows+rows[:1])

    def test_truncated_tail(self):
        cues, rows = sample()
        for row in rows:
            row['hi'] = int(cues[-1]['end']*16000)
        self.assertEqual(len(correct(cues,rows)[1]),1)

    def test_timing_defects(self):
        for mark in (['别',6.625,6.75],['发',6.625,6.625],['发',0,1],['发',6.625,float('inf')]):
            cues,rows = sample()
            cues[1]['caption_chars'][5] = mark
            self.unchanged(cues,rows)
        del cues[1]['caption_chars']
        self.unchanged(cues,rows)

    def test_no_invention_or_semantic_rewrite(self):
        for old,new in [('方发','好方法'),('方发','法'),('方，发','方，法'),('三年','四年'),
                        ('十万','百万'),('他','她'),('买入','卖出'),('不敢','很敢'),('下跌','上涨'),
                        ('张山','张三'),('北经','北京'),('林源','林园'),('苹裹','苹果'),
                        ('公司','企业'),('办法','方法'),('方法','方法')]:
            with self.subTest(old=old,new=new):
                self.unchanged(*sample(old,new))

    def test_ordinary_multi_character_edit(self):
        cues,rows = sample('骨漂','股票')
        revised,changes = correct(cues,rows)
        self.assertEqual(revised[1]['text'],'我们觉得股票值得大家学习。')
        self.assertEqual(changes[0]['original'],'骨漂')


if __name__ == '__main__':
    unittest.main()
