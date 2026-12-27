"""A bad excerpt must neither discard other evidence nor amend the source."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as pc
import source_readback as sr
import transcript_audit as ta
import transcript_impact


TEXT = '这次老张先发言。大家说好。嗯。张后来又谈了一次。之后老张走了。'


def issue(idx, word='老张'):
    return dict(sentence_id=idx, suspect_quote=word, kind='unintelligible_term', reason='专名疑似误识')


def response(items):
    return json.dumps(dict(verdict='needs_audio', issues=items, explanation='需复核'))


def audit(tmp_path, items, second=None):
    replies = iter([response(items), response(items if second is None else second)])
    result = ta.review(TEXT, '嘉宾', 'model', lambda *_: next(replies), tmp_path/'audit.json')
    assert next(replies, None) is None
    return result


@pytest.mark.parametrize('bad', [issue(3), issue(3,'其他人'), issue(4,'大家')])
def test_mixed_report_never_moves_the_word_or_prunes_real_issues(tmp_path, bad):
    proof = audit(tmp_path, [issue(0), bad, issue(4)])
    assert not proof['passed'] and not proof['audio_verified']
    assert [x['sentence_id'] for x in proof['issues']] == [0, 4]
    invalid, = proof['invalid_issue_evidence']
    assert invalid['reported_suspect_quote'] == bad['suspect_quote']
    assert invalid['quote'] == ta.sentences(TEXT)[bad['sentence_id']]
    assert 'suspect_quote' not in invalid
    assert transcript_impact.assess(TEXT, proof, lambda *_: pytest.fail('waiver')) is proof
    assert ta.review(TEXT, '嘉宾', 'model', lambda *_: pytest.fail('bad cache'),
                     tmp_path/'audit.json') == proof


@pytest.mark.parametrize('items', [[issue(3)], [issue(3), issue(2,'嗯')],
    [issue(0), issue(True)], [issue(0), issue(9)], [issue(0), issue(3,' ')],
    [issue(0), dict(issue(3),reason='')]])
def test_missing_or_invalid_evidence_alone_is_not_a_verdict(tmp_path, items):
    with pytest.raises(ValueError, match='invalid evidence'):
        audit(tmp_path, items)
    assert not (tmp_path/'audit.json').exists()


def test_exact_retry_wins_without_using_any_wrong_literal(tmp_path):
    proof = audit(tmp_path, [issue(0), issue(3)], [issue(3, '张后来')])
    assert not proof['invalid_issue_evidence']
    assert [x['suspect_quote'] for x in proof['issues']] == ['张后来']


def test_repeated_location_retains_stronger_initial_evidence(tmp_path):
    first = [issue(0), issue(3), issue(4)]
    second = [dict(issue(4), kind='ambiguous_number_or_negation', reason='名词不清'),
              issue(3), issue(0)]
    proof = audit(tmp_path, first, second)
    assert [x['sentence_id'] for x in proof['issues']] == [0,4]
    assert len(proof['invalid_issue_evidence']) == 1


def test_complete_sentence_window_is_listened_but_cannot_edit_or_approve(tmp_path, monkeypatch):
    proof = audit(tmp_path, [issue(0), issue(3)])
    rows = [dict(text=s, start=i*5, end=(i+1)*5) for i,s in enumerate(ta.sentences(TEXT))]
    sha = 'a'*64
    seen = []
    def observe_windows(src, cues, indices, work, fingerprint, release):
        seen.extend(indices)
        return dict(sha=fingerprint, transcript_sha256=ta.text_digest(TEXT), obs=[])
    monkeypatch.setattr(sr, '_observe_windows', observe_windows)
    monkeypatch.setattr(sr, 'repairs', lambda *_: pytest.fail('unbound correction'))
    error = pc.VisualQualityError('保留原判')
    with pytest.raises(pc.VisualQualityError, match='保留原判'):
        pc._resolve_audio(None, rows, [dict(start=0,end=4)], '嘉宾', '', tmp_path, '',
                          dict(passed=True,source_sha256=sha), error, proof)
    assert seen == [(0,3,False),(3,5,False)]
    record = json.loads((tmp_path/'asr_recheck.json').read_text())
    assert record['decision']=='unresolved' and 'changes' not in record
    assert record['readback_context'][0]['quote'] == rows[3]['text']
    assert record['issues'] == error.story_asr_issues == proof['issues']
    assert not hasattr(error,'revised_subtitles')
