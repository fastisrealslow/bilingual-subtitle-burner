from pathlib import Path
import sys
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'linyuan'),str(ROOT/'linyuan'/'fc')]
import produce_cn as p
import editorial_policy as policy
from short_reply_retry import remaining


@pytest.mark.parametrize('cue,display',[
    ('大家都会来，不一定。','大家都会来，不一定'),
    ('这个问题很难，未必。','这个问题很难，未必'),
    ('他建议先看，没有问题。','他建议先看没有问题'),
    ('这个行业都能发展不见得。','这个行业都能发展不见得'),
    ('我也不见得。','我也不见得'),
    ('我们能追上，不见得。','我们能追上，不见得'),
])
def test_keep_only_source_rebuttal(cue,display):
    entries=[dict(start_sec=0,end_sec=3,zh=cue)]
    for proposed in [display,display.replace('，','')]:
        row,=p.apply_semantic_groups(entries,[proposed],20)
        assert row['zh']==display
        assert ''.join(v[0] for v in row['caption_chars'])==display
        assert all(v[1]==v[2] for v in row['caption_chars'] if v[0]=='，')


def test_do_not_erase_the_old_guard():
    bad='你跟着里边肯定能赚钱不见得'
    assert policy.transcript_integrity_error(bad)
    assert not p.spoken_reply_breaks([dict(zh=bad)])


def test_never_repeat_delivered_footage():
    sha='b'*64
    entry=dict(production_dispatch_run_id=51,slug='a',source_url='url',camera_replay=dict(previous_run=45),
               experiment_mother_sha256=sha,spoken_discovery_only=True,output_layout='landscape')
    fp=dict(transcript_ngrams=list(range(12)))
    part=dict(status='verified',final='second.mp4',segments=[dict(start=120,end=166)],
              source_sha256=sha,fingerprints=fp)
    art=dict(slug='a',run_id=51,source_url='url',parts=[part])
    def probe(count=1,st=30,match=False):
        return remaining([entry],[art]*count,sha,51,lambda *args:
                (['second.mp4'],[([2,6,st,st+50,'f'*64],fp if match else dict(transcript_ngrams=list(range(30,45))))]))
    assert probe()['shots'][0][:2]==[2,6]
    assert not probe(0) and not probe(2)
    assert not probe(st=71) and not probe(match=True)
    part['status']='unknown'
    assert not probe()
    part['status']='verified'
    entry['publication_quarantined']=True
    assert not probe()
