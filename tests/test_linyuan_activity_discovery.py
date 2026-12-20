import copy
from pathlib import Path
import sys

import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import activity_discovery as d
import activity_match as m
from activity_topics import resolve_topic,append_topic_argument

A='a'*64
B='b'*64
T=dict(id=42,name='投资实录',mission_id=91)
ROW=dict(topic_id=42,name='投资实录',mission_id=91,hits={'search:投资':1})
RULE=dict(entry='official_topic_only',topic_name='投资实录',mission_id=91,requirements_verified=True,
          opens_at=20,closes_at=200000,min_duration_sec=60,rule_url='https://www.bilibili.com/opus/99')
PROOF=dict(self_made=True,synthetic_media=False,evidence='shoot log',
           approved_rules=[RULE['rule_url']],approved_topic_ids=[42])


def test_merge_by_id_not_name():
    result=d.candidates({'type':{'topics':[dict(topic_name=T['name'],topic_id=42,mission_id=91)]},
        'search:投资':{'result':{'topics':[T,dict(T,id=43),dict(T,id=44,mission_id=0),dict(T,name='经济学考研')]}}})
    assert len(result)==2 and result[0]['hits']=={'type':1,'search:投资':1}
    assert result[1]['topic_id']==43


@pytest.mark.parametrize('bad,status',[('info','inactive'),('mission/check','unbound'),('type/check','category_excluded'),('none','active')])
def test_verify(bad,status):
    def call(path,**kwargs):
        if path==bad:return {}
        return {'info':dict(T,is_valid=True,mission_state=1),'mission/check':dict(state=1,mission_id=91),
                'type/check':dict(code=0)}[path]
    assert d.verify(dict(ROW),call)==status


def run(rule=RULE,proof=PROOF,fresh=True,duration=61,status='active'):
    parts={sha:dict(title='投资实录',duration_sec=duration) for sha in [A,B]}
    report=dict(checked_at=100,topics=[dict(ROW,status=status,summary='')])
    catalog=dict(campaigns=[dict(managed_by=m.MANAGED)],original_reviews={A:proof},verified_rules={'42':rule})
    return m.match(report,(fresh,parts,{}),catalog,{}),catalog['campaigns']


def test_topic_to_real_publisher_without_submission():
    report,rows=run()
    assert report['eligible_pairs']==1 and rows[0]['approved_video_sha256']==[A]
    assert rows[0]['closes_at']==100+m.TTL
    def read(*args,**kw):return {'top_details':{'topic_item':T}}
    topic=resolve_topic(rows,A,61,150,reader=read)
    cmd=[]
    append_topic_argument(cmd,topic,151)
    assert cmd==['--topic-id','42','--original-sha256',A,'--mission-id','91','--topic-name','投资实录']
    assert not resolve_topic(rows,B,61,151,reader=read)
    assert not resolve_topic(rows,A,61,100+m.TTL,reader=read)


@pytest.mark.parametrize('case',[dict(fresh=False),dict(duration=59),dict(status='unknown'),
    dict(rule=dict(RULE,closes_at=100)),dict(rule=dict(RULE,mission_id=92)),
    dict(proof=dict(PROOF,synthetic_media=True)),dict(proof=dict(PROOF,self_made=False)),
    dict(proof=dict(PROOF,evidence='')),dict(proof=dict(PROOF,approved_rules=[])),dict(rule={})])
def test_no_unsafe_activation(case):
    report,rows=run(**case)
    assert not rows and report['eligible_pairs']==0


def test_search_recovers_from_missing_recommendations():
    class Client:
        def call(self,path,public=False,params=None):
            if path.endswith('/search'):return {'result':{'topics':[T]}}
            if path.endswith('/info'):return dict(T,is_valid=True,mission_state=1)
            if path.endswith('/mission/check'):return dict(state=1,mission_id=91)
            if path.endswith('/type/check'):return dict(code=0)
            if not public: raise d.CollectionError('unavailable')
            if path.endswith('page/list'):return dict(list=[],total=0)
            return {'task_list':[dict(task_id=5,task_title='投资任务',topic_id=42,start_time=1,end_time=500)]}
    result=d.scan(Client(),100,pause=lambda _:None)
    assert result['topics'][0]['task_matches']==1 and result['errors']
    assert result['active_finance_tasks']==1


def test_post_checks_cannot_seed_discovery_or_cross_missions():
    from platform_collections import OWNER_MID
    bvid='BV1234567890'
    state={'published':{'s':dict(parts=[dict(bvid=bvid,ts=80,status='published')])}}
    report=dict(checked_at=100,topics=[dict(ROW,status='active',post_checks=[])])
    v=dict(bvid=bvid,state=0,owner=dict(mid=OWNER_MID),desc='#投资实录# #投资观察#',mission_id=92)
    m.reconcile_public(report,state,lambda *a,**kw:v,None)
    assert report['topics'][0]['post_checks']==[]
    v['mission_id']=91
    m.reconcile_public(report,state,lambda *a,**kw:v,lambda *a:'listed_on_official_topic')
    assert len(report['topics'])==1
    assert report['topics'][0]['post_checks']==[dict(bvid=bvid,status='listed_on_official_topic')]


def cardrow(name='投资理财必看'):
    import activity_topics as a
    card=dict(name='商业与财经',jump_title='立即参与',jump_url='https://www.bilibili.com/blackboard/era/test.html',
              card_desc='2030-01-01 23:59截止')
    row=dict(ROW,name=name,status='active',task_matches=0)
    data=dict(top_details=dict(topic_item=dict(id=42,name=name,description='投资知识')),
              functional_card=dict(traffic_card=card))
    row['card']=a.topic_card(row,data,100)
    return row,data


@pytest.mark.parametrize('name',['商业灵感交换市集','年度投资复盘','财经播客','财经热点观察','商业故事征集大会'])
def test_gated_topics_are_not_open(name):
    import activity_topics as a
    row,_=cardrow(name)
    assert not a.auto_option(row,100)


def test_auto_for_later_delivery_without_topic_approvals():
    import activity_topics as a
    row,data=cardrow()
    catalog={'campaigns':[],'original_sources':{B:dict(self_made=True,synthetic_media=False,
             covers_non_synthetic_edits=True,evidence='owned shoot receipt')}}
    result=dict(checked_at=100,topics=[row])
    m.match(result,(True,{},{}),catalog,{})
    part=dict(title='如何看待港股估值',source_sha256=B)
    opts=catalog['auto_topics']
    assert len(opts)==1 and not catalog['campaigns']
    matches=a.auto_matches(opts,catalog,A,part,102)
    assert a.resolve_topic(matches,A,65,102,reader=lambda *args,**kw:data)['mission_id']==91
    for change in [dict(title='闲聊'),dict(source_sha256=A),dict(synthetic_media=True),dict(render_mode='audio_card')]:
        assert not a.auto_matches(opts,catalog,A,dict(part,**change),102)
    assert not a.auto_matches(opts,catalog,A,part,100+m.TTL)
    assert not a.auto_matches(opts,{},A,part,102)
    assert not a.auto_option(dict(row,task_matches=1),100)
    data['functional_card']['traffic_card']['jump_title']='立即报名'
    assert not a.resolve_topic(matches,A,65,102,reader=lambda *args,**kw:data)


def test_fresh_stock_deduplicates_topic_choice():
    import activity_topics as a
    rows=[cardrow(x)[0] for x in ['财经观察局','投资理财必看']]
    rows[0]['topic_id']=111
    report=dict(checked_at=100,topics=rows)
    catalog=dict(campaigns=[],original_reviews={A:dict(self_made=True,synthetic_media=False,evidence='original')})
    part=dict(title='投资方法',duration_sec=100)
    m.match(report,(True,{A:part,B:part},{}),catalog,{})
    assert report['original_count']==1 and report['eligible_pairs']==2
    matches=a.auto_matches(catalog['auto_topics'],catalog,A,part,101)
    assert matches[0]['topic_name']=='投资理财必看'


def test_previous_reward_requires_fresh_binding_duration_and_evidence(monkeypatch):
    import activity_topics as a
    row,data=cardrow('商业财经哔门会')
    monkeypatch.setattr(a,'REWARDED',{(42,91,row['name']):(row['card']['rule_url'],60)})
    option=a.auto_option(row,100)
    assert option['prior_reward'] and not a.auto_option(dict(row,mission_id=92),100)
    assert not a.auto_option(dict(row,card=dict(row['card'],rule_url='changed')),100)
    part=dict(title='效率提高成本降，生产型企业照样能赚钱',duration_sec=170)
    catalog={'campaigns':[],'original_reviews':{A:dict(self_made=True,synthetic_media=False,evidence='record')}}
    assert not a.auto_matches([option],{},A,part,101)
    assert not a.auto_matches([option],catalog,A,dict(part,duration_sec=59),101)
    rows=a.auto_matches([option],catalog,A,part,101)
    assert a.resolve_topic(rows,A,60,101,reader=lambda *x,**kw:data)['mission_id']==91
    assert not a.resolve_topic(rows,A,59,101,reader=lambda *x,**kw:data)
    for key in ('creation_statement','synthetic_media','ai_voice','ai_generated','synthetic_video'):
        assert not a.select_topic(None,A,170,101,dict(part,**{key:True}))


def test_archive_fields_separate_from_listing():
    archive=dict(bvid='BVtest',topic_id=42,mission_id=91,tid=207,copyright=1,state=0,
                 no_public=0,is_only_self=0,source='',tag=ROW['name']+',林园')
    assert m.verify_submission(archive,ROW,'BVtest')=='verified'
    assert m.verify_submission(dict(archive,creation_statement={'id':1}),ROW,'BVtest')=='statement_present'
    assert m.verify_submission(dict(archive,copyright=3),ROW,'BVtest')=='fields_differ'
