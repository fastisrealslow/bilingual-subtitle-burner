import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"linyuan"))
from live_tracking import crop_box, geometry_obstruction, avoid_overlays


def test_gap_between_two_zoom_levels():
    # The old 1.3x preset is too wide, but the face still fits in this corridor.
    face=(560,200,160,230)
    marks=[(0,0,444/1280,1),(836/1280,0,1,1)]
    crop=crop_box(face,1280,720,exclusions=marks)
    x,y,w,h=crop
    assert 444<=x and x+w<=836 and 316<=w and 235<=h
    assert y+.22*230<=200 and y+h>=432 and all(p%2==0 for p in crop)
    assert avoid_overlays(crop,face,1280,720,marks)==crop


@pytest.mark.parametrize("face,marks",[
    ((560,200,160,230),[(0,0,.48,1)]),
    ((560,32,160,230),[(0,0,.12,1)]),
    ((560,200,160,230),[(0,0,500/1280,1),(790/1280,0,1,1)]),
    ((560,200,160,230),[(0,0,1,.24)]),
])
def test_no_resize_or_padding_over_a_real_obstruction(face,marks):
    with pytest.raises(ValueError,match="来源角标无法避开"):
        crop_box(face,1280,720,exclusions=marks)


import camera_recovery as camera

def face(x=405,y=60,w=300,h=395):
    return (x,y,w,h,x+.3*w,y+.3*h,x+.7*w,y+.3*h,x+.5*w,y+.5*h,
            x+.3*w,y+.72*h,x+.7*w,y+.72*h)


def shots(groups=None, marks=None):
    if groups is None:groups=[[face()],[face(574,122,316,367)]]*13
    if marks is None:marks=[(.81,.03,.98,.13),(.88,.135,.98,.16)]
    return list(camera.windows(1280,720,marks,groups))


def test_preserve_both_camera_angles_and_top_pixels():
    assert shots()
    for (x,y,w,h),band,proof in shots():
        assert not proof['final_quality_approved']
        assert proof['people']==proof['samples']==26
        assert y==0 and x+w<=1280*.81 and x<=405 and x+w>=890
        assert 60+band>=395*.22 and 0<band<115 and 528<=h<590
        assert not any(i%2 for i in (x,y,w,h,band))


def test_no_extra_band_on_centered_face_and_mirror():
    assert shots([[face(450,133,260,305)]]*24,[(.03,.04,.16,.12)])
    assert all(not band and x>=.16*1280 for (x,y,w,h),band,_ in
               shots([[face(450,133,260,305)]]*24,[(.03,.04,.16,.12)]))


@pytest.mark.parametrize('bad',[[],[face(y=-1)],[face(x=945)],[face(h=538)],
    [face(x=420),face(x=1040,w=170)],[face()[:4]],[face(x=float("nan"))]])
def test_one_failed_camera_can_never_be_cropped_away(bad):
    assert not shots([[face()]]*24+[bad])


@pytest.mark.parametrize('mark',[(0,.01,1,.12),(.72,.02,.69,.04),(.3,.23,.65,.38),(.16,.42,.66,.75)])
def test_never_cover_a_face_or_crop_through_a_title(mark):
    assert not shots(marks=[(.81,.03,.96,.13),mark])


def test_retry_scope_does_not_include_text_or_identity():
    assert camera.recoverable(ValueError('整段取景预检：源 4.80s，原始画面不足以保留完整人脸及头顶余量'))
    for error in ['该镜头未核实林园，不能切换到其他人','原话存在影响观点的识别歧义','封面人物核验失败','字幕校验失败','任务超时']:
        assert not camera.recoverable(ValueError(error))


from source_caption_reframe import measured_footer,refit


def captions():
    return [dict(frame=i,image_height=720,confidence=.99,text=s,rect=[.25,.89,.75,.94])
            for i,s in enumerate(['对价格敏感的人','我过去就有这样的习惯','回报取决于买价','从供需两边来看'])]


def test_remeasure_only_the_extra_margin():
    data=captions()
    measurement=measured_footer(data,720)
    assert measurement and .88<measurement[0]<.89
    regular=(0,.875,1,1)
    different=(0,.866,1,1)
    right=(.84,.875,1,1)
    assert refit([regular,different,right],measurement,[])==[(0,measurement[0],1,1),different,right]
    assert refit([regular],measurement,[regular])==[regular]


@pytest.mark.parametrize('fault',['image_height','repeat','confidence','movement','short','side'])
def test_no_precision_retry_for_unreliable_location(fault):
    rows=captions()
    if fault=='image_height':rows[0]['image_height']=600
    if fault=='repeat':
        for r in rows:r['text']=rows[0]['text']
    if fault=='confidence':rows[2]['confidence']=.78
    if fault=='movement':rows[2]['rect'][1]-=.011
    if fault=='short':rows.pop()
    if fault=='side':rows[3]['rect']=[.1,.89,.32,.94]
    assert not measured_footer(rows,720)


@pytest.mark.parametrize('bad',['moved','mark','text','small','unknown','ok'])
def test_embedded_interview_keeps_real_pixels(bad):
    import numpy as np
    frame=np.zeros((1280,1080,3),dtype=np.uint8)
    frame[350:1004]=170
    edges=[camera.embedded_edges(frame)]*50
    coverage=[0]*100
    coverage[69:73]=[.85]*4
    marks=[(.85,.07,.97,.12)]
    if bad=='moved':edges[-1]=(270,990)
    if bad=='unknown':edges[2]=None
    if bad=='mark':marks.append((.82,.44,.98,.57))
    if bad=='text':coverage=[0]*100
    if bad=='small':coverage[58:62]=[.8]*4
    result=camera.embedded_box(1080,1280,edges,coverage,marks)
    if bad=='ok':
        x,y,w,h=result
        assert w>=960 and h>=480 and 350<y and y+h<.69*1280 and not any(q%2 for q in result)
    else:assert not result


@pytest.mark.parametrize('danger',['valid','pause','refutes','condition','not_new','wrong_hash','prior_issue','host'])
def test_new_host_turn_after_camera_loss(monkeypatch,danger):
    import story_answer_retry as sr
    import editorial_policy as ed
    import publishing_experiment as story
    monkeypatch.setattr(ed,'MIN_SECONDS',20)
    q='请问您第一次认识这家企业是什么时候？'
    event='我第一次看到这家企业的产品是在商场。'
    detail='我又去了别的城市的商场调查它的市场份额。'
    tail='最近您去做直播了，能讲讲吗？'
    if danger=='refutes':tail+='不过前面的话说错了。'
    if danger=='condition':tail+='条件是什么？'
    if danger=='not_new':tail='我还去了另外一家商店。'
    lines=[q,event,detail,tail]
    cues=[dict(start=i*10.,end=i*10.+9.5,text=s) for i,s in enumerate(lines)]
    if danger=='pause':cues[3]['start']=29.6
    text=''.join(lines)
    story_proof=dict(version=story.VERSION,kind='personal_story',transcript_sha256=story.digest(text),
                     subject_quote=q,event_quote=event,detail_quote=detail)
    picked=dict(start=0,end=3,selection_method='source_question_answer_v2',story_selection=story_proof)
    proof=dict(automatic_only=True,review_protocol=2,requires_audio_review=False,issues=[],
               transcript_sha256=ed.text_digest(text),claim_quote=event,reasoning_quote=event,conclusion_quote=detail)
    if danger=='wrong_hash':proof['transcript_sha256']='0'*64
    if danger=='prior_issue':proof['requires_audio_review']=True
    if danger=='host':picked['field_dialogue']=True
    monkeypatch.setattr(ed,'review_error',lambda p:None)
    shortened=sr.camera_turn(cues,picked,proof)
    if danger=='valid':
        assert shortened['start']==0 and shortened['end']==2
        assert shortened['story_selection']==dict(story_proof,transcript_sha256=story.digest(q+event+detail))
    else:assert not shortened


@pytest.mark.parametrize('problem',['ok','complete_story','new_topic','unchanged_meaning',
                                    'no_omitted_qualification','bad_flag','short_reason','stale'])
def test_separate_answer_and_boundary_review(tmp_path,problem):
    import json
    import story_answer_retry as sr
    a,b='您怎么认识的？当年我们做市场调查时认识，一起做了三个项目。','另外您今年还旅行吗？'
    cues=[dict(text=q) for q in (a,b)]
    original=dict(start=0,end=1,story_selection=dict(transcript_sha256=sr.story.digest(a+b)))
    candidate=dict(start=0,end=0,selection_method='story_camera_turn_v1',
                   story_selection=dict(transcript_sha256=sr.story.digest(a)))
    if problem=='stale':cues[1]['text']+='还有别的条件。'
    calls=[]
    def verify(prompt,schema):
        assert a in prompt and (b in prompt)==bool(calls)
        calls.append(prompt)
        result={k:k!=problem for k in schema['required']}
        result['reason']='已完整交代关系由来。' if problem!='short_reason' else '好'
        if problem=='bad_flag':result['no_omitted_qualification']=1
        return json.dumps(result)
    report=tmp_path/'confirmation.json'
    actual=sr.confirm_conclusion(cues,candidate,original,verify,report)
    assert (actual==candidate)==(problem=='ok')
    if problem=='stale':assert not calls
    if problem=='ok':
        assert len(calls)==2
        assert json.loads(report.read_text())['final_quality_approved'] is False


def test_probe_requires_independent_line_placement():
    data=captions()
    data[0]['rect'][1]=.892
    proof=measured_footer(data,720)
    line=(0,.876,1,1)
    assert refit([line],proof,[])==[line]
    new=dict(data[0],rect=[.29,.891,.71,.93])
    assert refit([line],proof,[],local_rows=[new],height=720)==[(0,proof[0],1,1)]
    for row in (dict(new,confidence=.82),dict(new,rect=[.15,.891,.35,.93]),dict(new,image_height=1080)):
        assert refit([line],proof,[],local_rows=[row],height=720)==[line]


@pytest.mark.parametrize('change',['ok','modified','image','wrong_input','scope','template','window','alias','other'])
def test_only_reframe_the_inspected_pre_caption_plate(tmp_path,change):
    import hashlib
    from landscape import verified_plate_window,source_window
    from presentation import PORTRAIT_LARGE_LIVE_REGION,portrait_review_layout
    plate=tmp_path/'plate.mp4'
    original=tmp_path/'out.mp4'
    plate.write_bytes(b'source picture')
    original.write_bytes(b'captioned picture')
    spec=portrait_review_layout('contrast',PORTRAIT_LARGE_LIVE_REGION)
    proof=dict(passed=True,ocr_scope='whole_picture_before_generated_captions',
        media_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),
        caption_free_plate_sha256=hashlib.sha256(plate.read_bytes()).hexdigest())
    meta=dict(layout_proof=spec,corner_review=proof)
    with pytest.raises(ValueError):source_window(meta)
    if change=='modified':plate.write_bytes(b'another image')
    if change=='image':proof['passed']=False
    if change=='wrong_input':original.write_bytes(b'different')
    if change=='scope':proof.pop('ocr_scope')
    if change=='template':spec['template']='landscape-live-in-picture-v1'
    if change=='window':spec['live_region']['width']-=4
    if change=='alias':plate=original
    if change=='other':meta['interview_context']={'illustration_cards':[{}]}
    if change=='ok':
        assert verified_plate_window(meta,plate,original)==PORTRAIT_LARGE_LIVE_REGION
    else:
        with pytest.raises(ValueError):verified_plate_window(meta,plate,original)


@pytest.mark.parametrize('error',['ok','placeholder','veto','score','missing','short_reason','boolean_index','mixed'])
def test_independent_retry_for_empty_title_label(error):
    from title_rewrite import review_schema, CHECKS
    from title_quote_retry import retry_request
    import json
    sentences=['当年是怎么做的？','我们每隔一周就去门店观察一次。']
    rows=[]
    for i in range(2):
        analysis=dict(a_guest_answer='他以前每隔一周就到门店去观察一次。',b_question_premise='问过去的做法',
                      c_reason='候选1标题' if error=='placeholder' else '标题')
        verdict=dict.fromkeys(CHECKS,True)
        verdict.update(index=i,appeal=4)
        rows.append(dict(a_analysis=analysis,b_verdict=verdict))
    if error=='veto':verdict['source_supported']=False
    if error=='score':verdict['appeal']=2
    if error=='missing':analysis.pop('a_guest_answer')
    if error=='short_reason':analysis['c_reason']='没有依据'
    if error=='mixed':analysis['c_reason']='标题把每隔一周到店观察的频率写清楚了。'
    if error=='boolean_index':verdict['index']=True
    schema=review_schema(2)
    res=retry_request(json.dumps(dict(reviews=rows)),schema,''.join(sentences),sentences,[dict(content='独立审核')])
    if error in ('ok','placeholder'):
        query,revised=res
        assert 'd_source_id' in str(revised) and 'd_source_id' not in str(schema)
        assert 'minLength' in str(revised) and 'minLength' not in str(schema)
        assert analysis['a_guest_answer'] not in str(query)
    else:assert not res


@pytest.mark.parametrize('case',['ok','unknown','bad_count','third','weak','cut','off','one','missing','last','nan','short','few'])
def test_full_video_closeups_require_repeated_host_and_real_guest(case):
    from camera_turns import classify
    guest,host=(.56,1),(.16,2)
    rows=[host]*100+[guest]*100+[host]*50+[guest]*350
    turns=[(0,5),(10,12.5)]
    if case=='unknown': rows[20]=None
    if case=='bad_count':turns.append((18,20))
    if case=='third':rows[220]=(.2,3)
    if case=='weak':rows[122]=(.4,1)
    if case=='cut':rows[130]=host
    if case=='off':turns[1]=(13,14)
    if case=='one':turns.pop()
    if case=='missing':rows[:12]=[None]*12
    if case=='last':rows[-20:]=[host]*20
    if case=='nan':rows[22]=(float('nan'),2)
    if case=='short':rows=rows[:330]
    if case=='few':rows[250:430]=[host]*180
    def run():return classify(rows,20,turns,lambda a,b:float(a==b))
    if case=='ok':
        result=run()
        assert result['other_face_frames']==150 and result['matched_frames']==450
        assert all(rows[int(t*20)]==guest for t in result['target_sample_times'])
        assert not result['final_quality_approved']
    else:
        with pytest.raises(ValueError):run()


def test_do_not_guess_a_question_end_within_a_cue():
    from camera_turns import questions
    lines=[dict(start=10.,end=12.,text='当时您见了谁？'),
           dict(start=12.,end=15.,text='见了我的同学。'),
           dict(start=15.,end=17.,text='后来呢？')]
    assert questions(lines)==[(0.,2.),(5.,7.)]
    lines[1]['text']='见谁？我见了同学。'
    assert not questions(lines)


@pytest.mark.parametrize('problem',['ok','conflict','short','once','reversed','changed','other','weak','absent'])
def test_time_contrast_needs_independent_restatement(problem):
    import spoken_impact as sp
    term='以前跟现在它就不同了'
    lines=[term+'，目前在家就能办手续。','以前要跑两个地方办理手续。']
    evidence=[dict(term=term,exact=3,sentence_id=0)]
    if problem=='conflict':lines[-1]+='不过我说错了。'
    if problem=='short':lines[1]='以前也行。'
    if problem=='once':lines.pop()
    if problem=='reversed':lines[-1]='现在需要去两次才可以办理。'
    if problem=='changed':lines[0]=lines[0].replace('以前','那时候')
    if problem=='other':evidence*=2
    if problem=='weak':evidence[0]['exact']=2
    if problem=='absent':lines[0]=term+'，其实我并不清楚。'
    found=sp.repeated_comparison(lines,evidence)
    assert bool(found)==(problem=='ok')
    if found:assert all(v in lines[int(k)] and term not in v for k,v in found.items())


@pytest.mark.parametrize('case',['isolated','large','confident','closeup','small_view','lost','unknown','third','touching'])
def test_only_one_unconfirmed_tiny_detection_can_be_rechecked(case):
    import numpy as np
    from camera_turns import check_small_detection
    a=np.array([100,120,230,260,.93])
    b=np.array([470,80,22,23,.81])
    image=np.zeros((600,680,3),np.uint8)
    if case=='large':b[3]=45
    if case=='confident':b[4]=.92
    if case=='lost':a[4]=.75
    if case=='touching':b[:2]=315,130
    def detect(view):
        if view.shape[0]<260:return [a] if case=='closeup' else []
        if case=='small_view':return [a,b]
        if case=='unknown':return []
        scale=view.shape[0]/600
        return [a*np.array([scale,scale,scale,scale,1])]
    boxes=[b,a,b] if case=='third' else [b,a]
    result=check_small_detection(image,boxes,detect)
    if case=='isolated':
        assert result[0] is a and result[1]['primary_checks']==2
    else:assert result is None


def test_duplicate_decoded_box_must_be_one_short_stationary_event():
    from camera_turns import single_transient
    a=dict(frame=60,box=[300,80,20,24])
    b=dict(frame=61,box=[300.2,80,20.1,24.2])
    assert single_transient([a],24)
    assert single_transient([a,b],24)
    assert not single_transient([a,b],15)
    assert not single_transient([a,b,dict(b,frame=62)],30)
    assert not single_transient([a,dict(b,frame=65)],30)
    assert not single_transient([a,dict(b,box=[302,80,20,24])],30)


@pytest.mark.parametrize('case',['good','hash','source','engine','host','cherry','missing','five',
                                'different','moving','angle','mixed','tail','text','old','stale',
                                'timing','speaker','reference','media','role','participant','noaudit'])
def test_cropped_interview_proof_follows_the_same_video_to_the_queue(case):
    from camera_turns import classify
    from fc import index as fc
    guest,host=(.56,1),(.16,2)
    ctx=classify([host]*100+[guest]*100+[host]*50+[guest]*350,20,
                 [(0,5),(10,12.5)],lambda a,b:float(a==b))
    sha='b'*64
    ctx.update(source_sha256='a'*64,media_sha256=sha,reference_sha256='e'*64,
               engine='alternating_closeups_yunet_sface_per_frame_cpu')
    proof=dict(same_person_frames=[1,2,3,4,5,6],sample_count=6,speaker='林园',
               media_sha256=sha,confidence=.95,motion=dict(passed=True),primary_face=True,
               sampling_scope='verified_guest_turns',engine='opencv_yunet_sface_cpu',
               sample_times=list(ctx['target_sample_times']))
    meta=dict(fingerprints=dict(sha256=sha),source_sha256='a'*64,render_mode='crop',
              layout_proof=dict(mode='landscape',subtitle_position='dedicated_footer'),
              editorial_profile=fc.experiment.TREATMENT,interview_context=ctx,
              final_live_identity=proof,duration_sec=30)
    if case=='hash':ctx['media_sha256']='c'*64
    if case=='source':meta['source_sha256']='c'*64
    if case=='engine':ctx['engine']='other'
    if case=='host':proof['sample_times'][0]=1
    if case=='cherry':proof['sample_times'][0]=ctx['target_sample_times'][0]=6.0
    if case=='missing':meta.pop('interview_context')
    if case=='five':proof['same_person_frames'].pop()
    if case=='different':proof['different_person_frames']=[3]
    if case=='moving':proof['motion']['passed']=False
    if case=='angle':ctx['minimum_guest_score']=.44
    if case=='mixed':ctx['participant_max_score']=.35
    if case=='tail':ctx['roles'][-1]['end_frame']-=1
    if case=='text':meta['layout_proof']['subtitle_position']='overlay'
    if case=='old':meta['editorial_profile']='baseline'
    if case=='stale':meta['render_mode']='direct'
    if case=='timing':ctx['question_times'][0]=(0,2)
    if case=='speaker':proof['speaker']='other'
    if case=='reference':ctx.pop('reference_sha256')
    if case=='media':proof['media_sha256']='c'*64
    if case=='role':ctx['roles'][0]['role']='unsupported'
    if case=='participant':ctx['roles'][0]['end_frame']+=1
    if case=='noaudit':ctx['passed']=False
    for delivery in (True,False):
        assert fc.final_person_verified(meta,delivery=delivery)==(case=='good')


@pytest.mark.parametrize('change',['full','queue','old','caption','newframe','window','small','time',
                                  'wrong_hash','missing','no_motion','full_only','primary','angle','ocr',
                                  'cut','tag','substituted','stale','context','no_plate','part','face'])
def test_large_picture_landscape_is_the_checked_full_height_conversion(change):
    from fc import index as fc
    import presentation,landscape
    source=dict(presentation.PORTRAIT_LARGE_LIVE_REGION)
    layout=landscape.in_picture_layout(source,'quiet')
    area=layout['live_region']
    sha='a'*64
    motion=dict(version=2026091201,passed=True,window=dict(area,height=layout['subtitle_region']['y']))
    face=dict(primary_face=True,media_sha256=sha,identity_region=area,sampling_scope='whole_timeline',
              motion=motion,full_window_motion=dict(motion,window=area),
              engine='opencv_yunet_sface_cpu',confidence=.9,speaker='林园',sample_count=6,
              same_person_frames=[1,2,3,4,5,6])
    frame=dict(input_sha256='b'*64,source_plate_sha256='c'*64,version=6,style='quiet',
               source_window=source,output_window=area,subtitle_timing_preserved=True)
    audit=dict(media_sha256=sha,passed=True,caption_free_plate_sha256='d'*64,
               ocr_scope='whole_picture_before_generated_captions')
    a=dict(resolution=dict(width=1280,height=720),render_mode='live_video_card',layout_proof=layout,
           final_live_identity=face,fingerprints=dict(sha256=sha),landscape_reframe=frame,corner_review=audit,
           presentation_version=4)
    if change in ('queue','tag','part','stale'):
        a.pop('presentation_version');a.pop('landscape_reframe');a.pop('corner_review')
        a.update(sha256=sha,status='verified',motion=motion)
    if change=='old':layout['template']='landscape-live-v5-quiet-readable-footer'
    if change=='caption':layout['subtitle_position']='footer'
    if change=='newframe':frame['output_window']={}
    if change=='window':face['identity_region']={}
    if change=='small':layout['live_region']=dict(area,width=968)
    if change=='time':frame['subtitle_timing_preserved']=False
    if change=='wrong_hash':face['media_sha256']='c'*64
    if change=='missing':face.pop('full_window_motion')
    if change=='no_motion':face['full_window_motion']['passed']=False
    if change=='full_only':motion['window']=area
    if change=='primary':face['primary_face']=False
    if change=='angle':face['sampling_scope']='verified_guest_turns'
    if change=='ocr':audit['passed']=False
    if change=='cut':layout['subtitle_region']['y']-=12
    if change=='tag':a['status']='rejected'
    if change=='substituted':frame['source_plate_sha256']=sha
    if change=='stale':a['sha256']='b'*64
    if change=='context':a['interview_context']={'roles':['participant']}
    if change=='no_plate':a.pop('landscape_reframe')
    if change=='part':a.pop('motion')
    if change=='face':face['same_person_frames']=[1,2,3,4]
    assert fc.portrait_release_ready(a)==(change in ('full','queue'))
