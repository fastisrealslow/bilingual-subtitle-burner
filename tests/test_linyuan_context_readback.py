import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from historical_queue import followup_batch,task
from recheck_quotes import shared_context
from transcript_audit import review


def test_context_requires_all_four_and_no_duplicate_binding():
    reads=['约九十万元','成本约九十万','约九十万','约九十万元']
    assert shared_context('成本约九十万元','九十万',reads)=='约九十万'
    assert not shared_context('九十万九十万','九十万',reads)
    assert not shared_context('成本约九十万元','九十万',reads[:3])
    assert not shared_context('成本约九十万元','九十万',reads[:3]+['约九万'])


def test_one_new_job_keeps_the_exact_old_interval():
    rows=[r for r in followup_batch() if r.get('prior_readback')]
    assert len(rows)==1
    r=rows[0]
    assert r['child']!=r['prior_readback']
    assert r['number_recheck'] and task(r['prior_readback'])['ranges']==task(r['child'])['ranges']


def test_decoder_agreement_cannot_clear_a_negative_review(tmp_path):
    def call(prompt,schema):
        assert '成本约九十万' in prompt
        return json.dumps(dict(verdict='needs_audio',explanation='两个金额有矛盾',
             issues=[dict(sentence_id=0,suspect_quote='九十万',kind='ambiguous_number_or_negation',
                          reason='同一成本后文说是九万，金额冲突')]))
    obs=[dict(quote='九十万',sensevoice=2,paraformer=2,agreement='成本约九十万')]
    result=review('成本约九十万，但成本是九万。','嘉宾','test',call,tmp_path/'review.json',observations=obs)
    assert result['passed'] is False and result['audio_verified'] is False
