from copy import deepcopy
from pathlib import Path
from io import BytesIO
import json
import sys
import zipfile

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import archive_timing as timing
from publishing_experiment import digest


@pytest.fixture
def sample(tmp_path):
    original=[dict(text='访谈',start=i,end=i+1,
        caption_chars=[['访',i,i+.6],['谈',i+.52,i+1]]) for i in range(12)]
    current=deepcopy(original)
    current[0]['caption_chars'][0][2]=.52
    path=tmp_path/'cues.json'
    path.write_text(json.dumps(original))
    gap=dict(picks=[dict(start=4,end=6)],transcript_sha256=digest(original))
    return path,original,current,gap


def test_clip_overlap_only_after_full_identity(sample):
    path,original,current,gap=sample
    assert timing.compatible(path,current,gap)
    assert current[0]['caption_chars'][0][2]==.52
    assert not timing.compatible(None,current,gap)
    assert not timing.compatible(path,current,dict(gap,correction={'version':1}))


@pytest.mark.parametrize('change',['letter','cue','start','end','previous','inside','next','huge',
                                  'new','hash','other','missing','raw','count'])
def test_any_other_difference_blocks(sample,change):
    path,original,current,gap=sample
    if change=='letter':current[0]['caption_chars'][0][0]='改'
    if change=='cue':current[0]['text']='文本'
    if change=='start':current[0]['start']=.01
    if change=='end':current[0]['caption_chars'][0][2]=.51
    if change in ('previous','inside','next'):
        i={'previous':3,'inside':5,'next':7}[change]
        current[i]['caption_chars'][0][2]=i+.52
    if change in ('huge','new'):
        original[0]['caption_chars'][0][2]=.75 if change=='huge' else .5
        gap['transcript_sha256']=digest(original)
        path.write_text(json.dumps(original))
    if change=='hash':gap['transcript_sha256']='b'*64
    if change=='other':current[-1]['extra']=True
    if change=='missing':path.unlink()
    if change=='raw':path.write_text('[]')
    if change=='count':current.pop()
    assert not timing.compatible(path,current,gap)


def test_fetch_only_original_bound_to_receipt(tmp_path,sample):
    _,original,current,gap=sample
    work=tmp_path/'ly-story-gap-test'/'_tmp'
    work.mkdir(parents=True)
    state=dict(dispatched=[dict(slug=work.parent.name,experiment_parent_slug='parent',
        recovery_origin_run_id=11,archive_gap=gap,source_url='https://example.com',experiment_mother_sha256='a'*64)])
    data=BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        z.writestr('batch_report.json',json.dumps(dict(slug='parent',source_context=dict(
            source_url='https://example.com',source_sha256='a'*64,passed=True))))
        z.writestr('_tmp/cues_raw.json',json.dumps(original))
    def get(command,timeout):
        if 'runs/11/artifacts' in command[-1]:
            return json.dumps(dict(artifacts=[dict(id=22,name='editorial-parent',size_in_bytes=3000)]))
        assert command[-1].endswith('artifacts/22/zip')
        return data.getvalue()
    timing.save_reference(work,state,'owner/repo',fetch=get)
    assert timing.compatible(timing.reference_path(work),current,gap)
    state['dispatched'][0]['source_url']='different'
    with pytest.raises(ValueError):timing.save_reference(work,state,'owner/repo',fetch=get)


@pytest.mark.parametrize('case',['both','left','free','adjacent','expanded','over_budget','text'])
def test_exact_neighbour_clipping_outside_excerpts(sample,case):
    path,old,_,gap=sample
    i=3 if case=='adjacent' else 0
    old[i]=dict(text='甲乙丙',start=i,end=i+1,caption_chars=[
        ['甲',i,i+.21],['乙',i+.21,i+.65],['丙',i+.61,i+1]])
    if case=='over_budget':old[i]['caption_chars'][1][1]=i+.12
    gap['transcript_sha256']=digest(old)
    path.write_text(json.dumps(old))
    current=deepcopy(old)
    current[i]['caption_chars'][1][1:]=[i+.25,i+.65 if case=='left' else i+.61]
    if case=='free':current[i]['caption_chars'][1][1]=i+.26
    if case=='expanded':current[i]['caption_chars'][1][1]=i+.2
    if case=='text':current[i]['caption_chars'][1][0]='改'
    assert timing.compatible(path,current,gap)==(case=='both')
