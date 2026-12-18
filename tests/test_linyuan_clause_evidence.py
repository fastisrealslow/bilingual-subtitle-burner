from pathlib import Path
import sys,json,pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from transcript_audit import review
from historical_queue import followup_batch,task


def test_retry_preserves_source():
    rows=[r for r in followup_batch() if r.get('previous_context')]
    assert len(rows)==1
    r=rows[0]
    assert task(r['previous_context'])['ranges']==task(r['child'])['ranges']


@pytest.mark.parametrize('assessment,count,accepted',[
    ('supported',2,True),('supported',1,False),('uncertain',2,False),('conflict',2,False),(None,2,False)])
def test_each_occurrence_must_agree(assessment,count,accepted,tmp_path):
    def run():
        def call(prompt,schema):
            assert 'clip_1' in schema['required']
            return json.dumps(dict(clip_1=assessment,verdict='clear',issues=[],explanation='文字连贯'))
        return review('用了三十年。','嘉宾','m',call,tmp_path/'a.json',observations=[
            dict(quote='三十年',agreement='用了三十年',cue_start=20,sensevoice=count,paraformer=2)])
    if accepted:
        assert run()['occurrences']=={'clip_1':'supported'}
    else:
        with pytest.raises(ValueError):
            run()
