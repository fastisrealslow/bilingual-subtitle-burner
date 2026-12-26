import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linyuan'))
import clip_index as index
import editorial_policy as editorial


def cue(start, end, text):
    def clock(t):
        return f'{t//3600}:{t//60%60:02}:{t%60:02}.00'
    return f'Dialogue: 0,{clock(start)},{clock(end)},Default,,0,0,0,,{text}\n'


class ClipIndexTest(unittest.TestCase):
    def setUp(self):
        self.ass = cue(0, 4, '白酒行业') + cue(12, 19, '谈谈现金流')
        self.desc = '本段讨论：原始说明\n\n发言时间：2025年3月1日。'

    def build(self, desc=None, tracks=None, **changes):
        tracks = tracks or [self.ass]
        names = [f'track-{n}.ass' for n in range(len(tracks))]
        digest = editorial.text_digest(''.join(map(editorial.ass_dialogue_text, tracks)))
        part = dict(subtitle_files=names, duration_sec=20, subtitle_text_sha256=digest)
        part.update(changes)
        with patch.object(Path, 'read_text', side_effect=tracks):
            return index.build(self.desc if desc is None else desc, '标题里的茅台', part, '.')

    def test_short_copy_and_date(self):
        desc, marks = self.build()
        self.assertEqual(desc, '00:00  白酒\n00:12  现金流\n\n'+self.desc)
        self.assertEqual(marks, [{'from': 0, 'content': '白酒'}, {'from': 12, 'content': '现金流'}])
        self.assertEqual(self.build(desc), (desc, marks))

    def test_activity(self):
        desc, marks = self.build('#活动#\n'+self.desc)
        self.assertTrue(desc.startswith('#活动#\n\n00:00 '))
        self.assertTrue(desc.endswith(self.desc))
        self.assertEqual(self.build(desc), (desc, marks))

    def test_preserve_existing_without_duplicate(self):
        desc = '00:01  白酒\n00:12  现金流\n\n'+self.desc
        result, marks = self.build(desc)
        self.assertEqual(result, desc)
        self.assertEqual([m['from'] for m in marks], [0, 1, 12])
        self.assertEqual(self.build(desc, subtitle_text_sha256='bad'), (desc, []))

    def test_leave_conflicts_intact(self):
        for desc in ('00:00 白酒\n00:18 现金流', '00:00 白酒\n00:59 错误',
                     '00:12 白酒\n00:00 现金流', '00:00 白酒', '很长'*310):
            self.assertEqual(self.build(desc), (desc, []))

    def test_invalid_artifact(self):
        for changes in (dict(duration_sec=float('nan')), dict(duration_sec=19),
                        dict(subtitle_files=['../file.ass']), dict(subtitle_files=[]),
                        dict(subtitle_text_sha256='bad')):
            self.assertEqual(self.build(**changes), (self.desc, []))
        for malformed in (self.ass.replace('00:12', '00:03'), self.ass.replace('00:12','00:72'),
                          self.ass.replace('00:19','00:21'), self.ass+'Dialogue: x'):
            self.assertEqual(self.build(tracks=[malformed]), (self.desc, []))

    def test_local_clock_concat(self):
        tracks = [cue(0, 9, '白酒'), cue(0, 9, '现金流')]
        for segments in ([], [dict(start=0,end=9)]*2):
            self.assertEqual(self.build(tracks=tracks, segments=segments), (self.desc, []))
        segments = [dict(start=300,end=310), dict(start=800,end=810)]
        _, marks = self.build(tracks=tracks, segments=segments)
        self.assertEqual(marks[-1], {'from': 10, 'content': '现金流'})

    def test_unknown_topic_uses_question_boundary(self):
        _, marks = self.build(tracks=[cue(0, 8, '请问怎么看待这个现象？')+cue(8, 16, '我们观察到变化')])
        self.assertEqual([m['content'] for m in marks], ['现场提问', '问题回应'])
        self.assertEqual(self.build(tracks=[cue(0, 6, '嗯嗯好的')]), (self.desc, []))

    def test_long_keeps_topic_at_first_cue(self):
        ass = (cue(0, 4, '白酒') + cue(89, 92, '现金') + cue(92, 94, '流')
               + cue(188, 192, '黄金') + cue(267, 269, '负债率'))
        _, marks = self.build(tracks=[ass], duration_sec=300)
        self.assertIn({'from': 89, 'content': '现金流'}, marks)
        self.assertEqual(len(marks), 4)


    def dialogue(self, answer=5.75, **changes):
        metadata = dict(column='field-dialogue-v1', speaker='林园', source_sha256='a'*64,
                        field_dialogue=dict(version=1, answer_sec=answer, source_sha256='a'*64))
        metadata.update(changes)
        return self.build(**metadata)

    def test_production_response_beats_topics_and_retains_later_anchor(self):
        desc, marks = self.dialogue()
        self.assertEqual(marks, [{'from': 0, 'content': '现场提问'},
                                 {'from': 5, 'content': '林园回应'},
                                 {'from': 12, 'content': '现金流'}])
        self.assertTrue(desc.endswith(self.desc))
        self.assertEqual(self.dialogue(desc=desc), (desc, marks))
        self.assertEqual(self.dialogue(9, speaker='访谈嘉宾')[1],
                         [marks[0], {'from': 9, 'content': '问题回应'}])

    def test_dialogue_without_topic_and_with_existing_manual_marks(self):
        ass = cue(0, 2, '这个情况呢') + cue(2, 19, '我想是这样的')
        self.assertEqual(self.dialogue(2, tracks=[ass])[1],
                         [{'from': 0, 'content': '现场提问'}, {'from': 2, 'content': '林园回应'}])
        manual = '00:00 行业背景\n00:10 经营现状\n\n原始说明'
        self.assertEqual(self.dialogue(desc=manual), self.build(desc=manual))
        self.assertEqual(self.dialogue(desc='00:00 手工时间点'), ('00:00 手工时间点', []))

    def test_dialogue_invalid_evidence_keeps_ordinary_timeline(self):
        ordinary = self.build()
        for answer in (True, None, '7', -1, 0, .7, 16, 20, float('inf'), float('nan')):
            self.assertEqual(self.dialogue(answer), ordinary)
        for sha in ('b'*64, 'a'*63, 'g'*64, None):
            self.assertEqual(self.dialogue(source_sha256=sha), ordinary)
        for sha in ('a'*63, 'g'*64, None):
            self.assertEqual(self.dialogue(source_sha256=sha, field_dialogue=dict(
                version=1, answer_sec=5, source_sha256=sha)), ordinary)
        for version in (True, '1', 2, None):
            self.assertEqual(self.dialogue(field_dialogue=dict(
                version=version, answer_sec=5, source_sha256='a'*64)), ordinary)
        self.assertEqual(self.dialogue(column='preview'), ordinary)
        self.assertEqual(self.dialogue(subtitle_text_sha256='wrong'), (self.desc, []))
        self.assertEqual(self.dialogue(tracks=[cue(0, 4, '没有回答')]), (self.desc, []))


class SingleAnswerTest(unittest.TestCase):
    def test_aspects_require_different_audible_evidence(self):
        self.assertEqual(index._select([(0, 4, '产品怎么样'), (9, 14, '价格便宜')], 22, ''),
                         [(0, '产品'), (9, '价格')])
        self.assertEqual(index._select([(0, 4, '产品'), (9, 14, '产品')], 22, ''), [])
        self.assertEqual(index._select([(0, 4, '产品'), (18, 20, '价格')], 22, ''), [])
        self.assertEqual(index._select([(0, 4, '嗯'), (9, 14, '好了')], 22, '价格和收益'), [])

    def test_preserve_better_timeline_with_aspect_words(self):
        self.assertEqual(index._select([(0, 2, '医药产品'), (9, 12, '价格'), (14, 18, '茅台')], 22, ''),
                         [(0, '医药'), (14, '茅台')])
