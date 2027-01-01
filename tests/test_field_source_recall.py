"""Discovery may nominate real events, never authorize a reupload."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import pytest
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'linyuan/fc'),str(Path(__file__).resolve().parents[1]/'linyuan')]
import index as fc
import field_source_recall as recall
import dispatch_on_runner as runner


@pytest.fixture
def example(tmp_path):
    mid='5555555555555555'
    vid='1234567890123456'
    title='林园炒股秘籍《某投资策略会》2020.9.20'
    media='https://f.video.weibocdn.com/a.mp4?media_id='+vid+'&template=1280x720.25.0'
    row=dict(id='weibo_search:'+mid,url='https://m.weibo.cn/detail/'+mid,
             video_url=media,title=title,author='发布机构',source='weibo_search',
             extra=dict(raw_text=title,mid=mid,video_object_id='1034:'+vid,
                        video_url=media,has_video=True,duration=1810))
    state=dict(published={'old':dict(bvid='BVxxxx')},rejected=[],dispatched=[],pending_retry=[])
    path=tmp_path/'catalogue.json'
    path.write_text(json.dumps(dict(research_only_mids=[],research_only_videos=[],
        quarantined_non_target=[],verified_sources=[])))
    return row,state,path


@pytest.mark.parametrize('title',['林园炒股秘籍《某投资策略会》2020.9.20','【林园】圆桌论坛：交流投资经验',
    '林园老师新书发布会互动交流','林园2020年10月26日最新讲话：第四季度的投资方向',
    '林园财富秘诀《财富论坛》2007.05.30'])
def test_only_additional_story_shortage(example,monkeypatch,title):
    row,state,path=example
    row['title']=row['extra']['raw_text']=title
    old=deepcopy((row,state))
    nom=recall.nominations
    monkeypatch.setattr(recall,'nominations',lambda items,s,f:nom(items,s,f,registry=path))
    def pick(s,needed):
        return fc.pick_for_shortfall([row],s,5,{},treatment_needed=needed,
                                     field_nominations=runner.runner_field_nominations)
    # The packed FC runtime has no research callback, even with a forged flag.
    assert not fc.pick_for_shortfall([row],dict(state,_field_discovery=True),5,{},treatment_needed=True)
    assert not pick(state,True)
    assert not pick(dict(state,_field_discovery=True),False)
    chosen,=pick(dict(state,_field_discovery=True),True)
    assert chosen['title']==title and chosen['page_url']==row['url']
    assert not chosen['extra'].get('media_verified')
    assert (row,state)==old


@pytest.mark.parametrize('case',['repost','mention','reference','speaker','no_reprint','wrong_media',
    'wrong_id','duration','audio','terms','held','sibling','attempted','pending','duplicate','raw','low','blocked'])
def test_restrictions(example,case):
    row,s,path=example
    x=row['extra']
    inputs=[row]
    if case=='repost':row['title']=x['raw_text']='//@别人:'+row['title']
    if case=='mention':row['title']=x['raw_text']='某老师解说林园投资交流会'
    if case=='reference':x['source_role']='reference'
    if case=='speaker':row['author']='园园滚雪球'
    if case=='no_reprint':x['no_reprint']=1
    if case=='wrong_media':x['video_object_id']='1034:1234567890123999'
    if case=='wrong_id':row['id']+='1'
    if case=='duration':x['duration']=1199
    if case=='audio':row['title']=x['raw_text']=row['title']+'录音版'
    if case=='terms':row['title']=x['raw_text']=row['title']+'请勿转载'
    if case=='held':
        d=json.loads(path.read_text())
        d['research_only_videos']=[dict(source_parent_id='weibo:'+x['video_object_id'])]
        path.write_text(json.dumps(d))
    if case=='sibling':inputs.append(dict(row,extra=dict(x,direct_dispatch=False,mid='321')))
    if case=='attempted':s['dispatched'].append(dict(source_url=row['url']))
    if case=='pending':s['pending_retry'].append(dict(key=row['id']))
    if case=='duplicate':
        inputs.append(dict(row,url='other',id='other'))
        s['published']['old']['source_url']='other'
    if case=='raw':x['raw_text']='different'
    if case=='low':row['video_url']=x['video_url']=x['video_url'].replace('1280x720','854x480')
    if case=='blocked':x['diagnostic_only']=True
    assert not recall.nominations(inputs,s,fc,registry=path)


def page_sample():
    b='BV1234567890'
    title='专访林园，揭秘看好赛道'
    part='对话林园，揭秘看好赛道'
    row=dict(source='bilibili_collection',url='https://www.bilibili.com/video/'+b+'?p=2',
             id='bilibili_search:'+b+':p2',title='林园 P2 '+part,author='机构',
             extra=dict(bvid=b,cid=222,page=2,duration=1900,metadata_status='known_duration',
             source_role='mother_candidate',direct_dispatch=True,no_reprint=0,collection_title=title))
    page=dict(page=2,cid=222,duration=1900,part=part,dimension=dict(width=1280,height=720))
    data=dict(bvid=b,title=title,owner=dict(name='机构',mid=111),pages=[page],rights=dict(no_reprint=0))
    return row,data


@pytest.mark.parametrize('case',['ok','page','cid','repeat','owner','registered','blocked','absent',
                                 'duration','rotate','video','low','title','timeout','unverified'])
def test_current_page_verification(example,case):
    _,s,path=example
    row,data=page_sample()
    seeds=[]
    pg=data['pages'][0]
    if case=='page':row['url']=row['url'][:-1]+'1'
    if case=='cid':pg['cid']+=1
    if case=='repeat':data['pages']*=2
    if case=='owner':data['owner']['name']='另一个人'
    if case=='registered':s['dispatched'].append(dict(source_url=row['url']))
    if case=='blocked':seeds.append(dict(bvid=data['bvid'],no_reprint=1))
    if case=='absent':data.pop('rights')
    if case=='duration':pg['duration']+=5
    if case=='rotate':pg['dimension']['rotate']=1
    if case=='video':data['bvid']='BV0987654321'
    if case=='low':pg['dimension']['height']=480
    if case=='title':data['title']+='更改'
    if case=='unverified':data['rights']['no_reprint']=1
    def fetch(b,t):
        if case=='timeout':raise TimeoutError()
        return data
    checked=recall.refresh_pages([row],s,fc,seeds,fetch=fetch)
    assert bool(checked)==(case=='ok')
    if checked:
        state=dict(s,_checked_event_pages=checked)
        assert recall.nominations([row],state,fc,registry=path)=={id(row)}
        checked[next(iter(checked))]-=601
        assert not recall.nominations([row],state,fc,registry=path)
