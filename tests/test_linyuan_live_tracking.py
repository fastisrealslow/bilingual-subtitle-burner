import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
from live_tracking import crop_box,complete_face


def test_same_source_gallery_requires_direct_primary_match_without_identity_drift(tmp_path):
    from live_tracking import verified_identity_gallery,source_reference_samples
    for i in (1,2,3):(tmp_path/f'identity_{i}.jpg').write_bytes(bytes([i]))
    report=dict(passed=True,visual_identity=dict(same_person_frames=[1,2,2,'../3',True,99],different_person_frames=[3]))
    paths=source_reference_samples(tmp_path,report)
    assert [p.name for p in paths]==['identity_1.jpg','identity_2.jpg']
    assert source_reference_samples(tmp_path,{**report,'passed':False})==[]
    # The second face resembles the admitted side pose but not the original
    # reference. It cannot enter the bank through that intermediate match.
    values={'identity_1.jpg':['side'],'identity_2.jpg':['other']}
    scores={('primary','side'):.58,('primary','other'):.20,('side','other'):.90}
    features,proof=verified_identity_gallery('primary',paths,lambda p:values[p.name],
        lambda a,b:scores[(a,b)],.363)
    assert features==['primary','side']
    assert proof[1]['accepted_primary_scores']==[]
    assert all(len(p['sha256'])==64 for p in proof)


@pytest.mark.parametrize('face',[(885,200,90,104),(860,210,70,74)])
def test_883_retains_more_source_pixels_before_rejecting_small_crop(face):
    x,y,w,h=crop_box(face,1280,640)
    assert w>=316 and h>=235 and 632/w<=2 and 470/h<=2
    fx,fy,fw,fh=face
    assert x<fx and y<fy and x+w>fx+fw and y+h>fy+fh


def test_small_source_still_cannot_be_upscaled_past_two():
    with pytest.raises(ValueError):crop_box((50,50,60,60),300,200)


def test_actual_801_frame_keeps_valid_shot_scale_and_new_cut_fits_between_marks():
    import json
    from live_tracking import shot_crop
    from stable_framing import StableFraming
    data=json.loads((Path(__file__).parent/'fixtures/linyuan_801_crop.json').read_text())
    for i,row in enumerate(data['frames']):
        framing=StableFraming(30)
        framing.box=tuple(row['last']);framing.pending_cut=bool(i)
        box=shot_crop(framing,row['face'],data['width'],data['height'],0,row['marks'])
        x,y,w,h=box;fx,fy,fw,fh=row['face']
        assert w>=316 and h>=235
        assert x+8<=fx and fx+fw<=x+w-8
        assert y+fh*.22<=fy and fy+fh<=y+h-2
        assert all(not(x<c*1920 and x+w>a*1920 and y<d*1080 and y+h>b*1080)
                   for a,b,c,d in row['marks'])
        if i==0:assert box==tuple(row['last'])
        else:assert box[2]<1264  # Original 2.1x crop cannot fit the clean corridor.


def test_right_corner_mark_moves_crop_sideways_without_cutting_head():
    from live_tracking import avoid_overlays
    face=(730,140,350,360)
    box=(420,4,1262,938)
    logo=(1480/1920,35/1080,1840/1920,135/1080)
    fixed=avoid_overlays(box,face,1920,1080,[logo])
    assert fixed[2:]==box[2:] and fixed[1]==box[1]
    assert fixed[0]+fixed[2]<1480 and fixed[0]<=face[0]


def test_stable_pan_cannot_reintroduce_a_source_mark():
    from stable_framing import StableFraming
    f=StableFraming(30);f.box=(420.,4.,1262.,938.)
    face=(730,140,350,360);logo=(1480/1920,35/1080,1840/1920,135/1080)
    box=f.update((420,4,1262,938),face,1920,1080,30,exclusions=[logo])
    assert box[0]+box[2]<1480
    assert f.proof()['crop_samples'][-1]['crop']==list(box)


def test_overlay_covering_the_face_cannot_be_cropped_away():
    from live_tracking import avoid_overlays
    with pytest.raises(ValueError,match='保留完整人脸'):
        avoid_overlays((0,0,640,480),(180,120,200,200),640,480,[(.3,.3,.6,.6)])


def test_source4_larger_closeup_can_reframe_without_lowering_face_margins():
    from live_tracking import shot_crop, avoid_overlays
    from stable_framing import StableFraming
    # Actual failed frame re-detected with the production 960px YuNet path.
    # The 398x296 locked shot cannot contain the newly larger 221x271 face.
    face=(829.0,419.7,221.0,270.9)
    framing=StableFraming(30)
    framing.box=(1100.,452.,398.,296.)
    marks=[(.198,.203,.246,.293),(.742,.653,.815,.786)]
    with pytest.raises(ValueError):
        avoid_overlays(framing.box,face,1920,1080,marks)
    fixed=shot_crop(framing,face,1920,1080,528,marks)
    assert avoid_overlays(fixed,face,1920,1080,marks)==fixed
    assert fixed[2]>398 and fixed[3]>296
    assert framing.proof()['cut_frames']==[]  # not falsely called a detected cut
    assert len(framing.proof()['geometry_reframes'])==1
    for n in range(529,560):
        next_box=shot_crop(framing,face,1920,1080,n,marks)
        assert next_box[2:]==fixed[2:]
    assert len(framing.proof()['geometry_reframes'])==1
    with pytest.raises(ValueError):
        shot_crop(framing,face,1920,1080,560,[(.4,.35,.6,.7)])


@pytest.mark.parametrize('face',[(120,85,250,270),(390,90,170,220)])
def test_profile_geometry_keeps_head_and_chin_margins(face):
    assert complete_face(face,632,470)


@pytest.mark.parametrize('face',[(120,0,250,270),(120,100,250,380),(-15,60,250,270),(500,60,250,270)])
def test_clipped_head_chin_and_sides_remain_rejected(face):
    assert not complete_face(face,632,470)


def test_camera_cut_reframes_target_instead_of_staying_on_background():
    before=(770,220,340,340)
    after=(240,180,180,180)
    boxes=[crop_box(f,1920,1080) for f in (before,after)]
    assert boxes[0][0]>boxes[1][0]+200
    for face,(x,y,w,h) in zip((before,after),boxes):
        fx,fy,fw,fh=face
        assert 0<=x<x+w<=1920 and 0<=y<y+h<=1080
        assert x<fx and y<fy-fh*.18 and x+w>fx+fw and y+h>fy+fh
        assert abs(w/h-632/470)<.01


def test_measured_station_logo_is_excluded_without_cutting_wide_shot_head():
    # Actual #647 source-frame YuNet box and source-quality logo rectangle.
    face=(305.6,194.1,106,130.1)
    logo=(.153645833,.119444444,.195833333,.135185185)
    original=crop_box(face,1920,1080)
    corrected=crop_box(face,1920,1080,exclusions=[logo])
    assert original[1]<logo[3]*1080
    assert corrected[1]>logo[3]*1080
    assert corrected[1]<=face[1]-face[3]*.22


@pytest.mark.parametrize('initial_face,face_width',[(True,120),(False,120),(True,80)])
def test_mid_render_failure_keeps_exact_source_frames(tmp_path,monkeypatch,initial_face,face_width):
    import cv2
    import numpy as np
    import json
    from types import SimpleNamespace
    from live_tracking import render_tracked
    # This case exercises the full decoder's failure evidence; preflight has
    # its own identity/rewind tests and must not consume this stateful mock.
    monkeypatch.setattr('live_tracking.preflight_geometry',lambda *a:None)
    source=tmp_path/'source.mp4'
    writer=cv2.VideoWriter(str(source),cv2.VideoWriter_fourcc(*'mp4v'),10,(640,480))
    for i in range(60):writer.write(np.full((480,640,3),i*3,dtype=np.uint8))
    writer.release()
    reference=tmp_path/'reference.png'
    cv2.imwrite(str(reference),np.zeros((480,640,3),dtype=np.uint8))
    face=np.array([[160,120,120,160,180,160,240,160,200,200,180,240,240,240,.99]],dtype=np.float32)
    face[0,2]=face_width

    class Detector:
        calls=0
        def setInputSize(self,size):pass
        def detect(self,frame):
            self.calls+=1
            return None,face if self.calls==1 or (initial_face and self.calls==2) else None

    detector=Detector()
    recognizer=SimpleNamespace(alignCrop=lambda frame,face:frame,
        feature=lambda frame:frame,match=lambda *args:1.)
    monkeypatch.setattr(cv2,'FaceDetectorYN',SimpleNamespace(create=lambda *args,**kwargs:detector))
    monkeypatch.setattr(cv2,'FaceRecognizerSF',SimpleNamespace(create=lambda *args:recognizer))
    output=tmp_path/'tracked.mp4'
    with pytest.raises(ValueError,match='缺少人脸|达不到80%'):
        render_tracked(source,1,4,output,reference,('detector','recognizer'))
    proof=json.loads(output.with_suffix('.json').read_text())
    assert proof['passed'] is False
    assert not output.exists()
    # The exact remaining-frame bound now proves failure before the old
    # two-second no-face timeout. Evidence must still name the actual frame.
    accepted_initial=initial_face and face_width>=96
    assert proof['failure_source_time']==pytest.approx(1.9 if accepted_initial else 1.8)
    assert proof['encoded_frames']==proof['decoded_frames']==(10 if accepted_initial else 9)
    assert proof['failure_identity']==dict(frame=19 if accepted_initial else 18,detected=0,
        matched=0,eligible=0,guest_only=False,output_size=[632,470])
    assert proof['consecutive_no_face_seconds']==pytest.approx(.8 if initial_face and face_width<96 else .9)
    assert proof['identity_matched_below_min_size_frames']==int(initial_face and face_width<96)
    assert proof['largest_identity_matched_short_edge']==(face_width if initial_face else 0)
    directory=tmp_path/proof['evidence_directory']
    assert cv2.imread(str(directory/'failure.jpg')).shape==(480,640,3)
    assert proof['samples'] and all((directory/x['file']).is_file() for x in proof['samples'])


def test_interview_keeps_broll_frames_and_distinguishes_verified_participants(tmp_path,monkeypatch):
    import cv2,numpy as np,json
    from types import SimpleNamespace
    from live_tracking import render_tracked
    source=tmp_path/'interview.mp4';reference=tmp_path/'guest.png';host=tmp_path/'host.png'
    cv2.imwrite(str(reference),np.full((480,640,3),20,dtype=np.uint8))
    cv2.imwrite(str(host),np.full((480,640,3),100,dtype=np.uint8))
    writer=cv2.VideoWriter(str(source),cv2.VideoWriter_fourcc(*'mp4v'),10,(640,480))
    for n in range(100):writer.write(np.full((480,640,3),20 if n<40 else 100 if n<80 else 180+n-80,dtype=np.uint8))
    writer.release()
    face=np.array([[160,120,120,160,180,160,240,160,200,200,180,240,240,240,.99]],dtype=np.float32)
    detector=SimpleNamespace(setInputSize=lambda *a:None,
        detect=lambda frame:(None,None if frame.mean()>160 else face))
    recognizer=SimpleNamespace(alignCrop=lambda frame,f:frame,
        feature=lambda frame:0 if frame.mean()<60 else 1,
        match=lambda a,b,*args:1. if a==b else 0.)
    monkeypatch.setattr(cv2,'FaceDetectorYN',SimpleNamespace(create=lambda *a,**k:detector))
    monkeypatch.setattr(cv2,'FaceRecognizerSF',SimpleNamespace(create=lambda *a:recognizer))
    output=tmp_path/'tracked.mp4'
    proof=render_tracked(source,0,10,output,reference,('detector','recognizer'),
        context_crop=(0,0,640,400),participant_reference=host)
    assert proof['passed'] and proof['source_frames_preserved']
    assert (proof['matched_frames'],proof['other_face_frames'],proof['no_face_frames'])==(40,40,20)
    assert proof['verified_face_ratio']==.8
    assert [x['role'] for x in proof['roles']]==['guest','participant','source_illustration']
    cap=cv2.VideoCapture(str(output));cap.set(cv2.CAP_PROP_POS_FRAMES,90);ok,frame=cap.read();cap.release()
    assert ok and 175<float(frame[220:250,300:330].mean())<200
    assert frame[:10].mean()>240  # white fit, not black padding or a frozen portrait
    assert all(t<4 for t in proof['target_sample_times'])


def test_editorial_cards_preserve_timeline_and_do_not_count_as_people(tmp_path,monkeypatch):
    import cv2,numpy as np
    import interview_graphics as graphics
    source=tmp_path/'tracked.mp4'
    writer=cv2.VideoWriter(str(source),cv2.VideoWriter_fourcc(*'mp4v'),10,(632,470))
    for n in range(100):writer.write(np.full((470,632,3),40+n,dtype=np.uint8))
    writer.release()
    proof=dict(source_start=0,duration=10,frames=100,matched_frames=80,other_face_frames=0,
        roles=[dict(role='guest',start_frame=0,end_frame=80),dict(role='source_illustration',start_frame=80,end_frame=100)],
        target_reference_spans=[[0,80]],source_frames_preserved=True)
    monkeypatch.setattr(graphics,'GRAPHICS',{'test':dict(reviewed_start=0,reviewed_end=10,illustration_range=(8,10),spans=[(3,4,'财务思维'),(8,8.1,'财务思维')])})
    monkeypatch.setattr(graphics,'topic_card',lambda path,text,**kw:cv2.imwrite(str(path),np.full((470,632,3),250,dtype=np.uint8)))
    cues=[dict(start_sec=3,end_sec=4,zh='这是财务思维199元113元28亿元151亿元')]
    out=graphics.clean_interview_graphics(source,proof,cues,'test',tmp_path/'cards')
    assert out['source_timeline_preserved'] and not out['source_frames_preserved']
    assert out['matched_frames']==70 and out['editorial_card_frames']==11
    assert out['verified_face_ratio']==.7
    assert out['reformatted_illustration_frames']==19
    assert out['replaced_source_illustration_frames']==1
    assert out['context_picture_frames']==19
    assert out['illustration_cards'][0]['values']['2013']['profit_yi_yuan']==151
    assert all(not 3<=t<4 for t in out['target_sample_times'])
    cap=cv2.VideoCapture(str(source))
    assert cap.get(cv2.CAP_PROP_FRAME_COUNT)==100 and cap.get(cv2.CAP_PROP_FPS)==10
    for n in [29,30,39,40,79,80,99]:
        cap.set(cv2.CAP_PROP_POS_FRAMES,n);ok,frame=cap.read();assert ok
        assert (frame.mean()>240)==(30<=n<40 or n>=80)
    cap.release()
    graphics.GRAPHICS['test']['spans']=[(2,4,'财务思维')]
    with pytest.raises(ValueError,match='真人动态不足70%'):
        graphics.clean_interview_graphics(source,proof,cues,'test',tmp_path/'reject')
    with pytest.raises(ValueError,match='超出已复检画面范围'):
        graphics.clean_interview_graphics(source,{**proof,'duration':11},cues,'test',tmp_path/'outside')


def test_portrait_caption_band_can_fit_clean_guest_without_upscaling_past_two():
    import live_tracking as L
    import pytest
    from stable_framing import StableFraming
    marks=[(0,0,1,76/480),(0,441/480,1,1),(.67,.14,.94,.29)]
    face=(196,200,98,126)
    with pytest.raises(ValueError):L.checked_shot_crop(StableFraming(30,(680,752)),face,852,480,0,marks,0,30)
    box=L.checked_shot_crop(StableFraming(30,(680,640)),face,852,480,0,marks,0,30)
    x,y,w,h=box
    assert w>=340 and h>=320 and y>=76 and y+h<=441
    L.check_guest_crop(box,face,[face])
    with pytest.raises(ValueError):L.check_guest_crop(box,face,[face,(x+20,y+10,50,50)])
    with pytest.raises(ValueError):L.checked_shot_crop(StableFraming(30,(680,640)),face,852,480,0,
                                                       marks+[(0,0,1,.6)],0,30)


def test_stationary_portrait_rejects_motion_missing_identity_or_overlap():
    import pytest
    import numpy as np
    import guest_panel as G
    im=np.random.default_rng(3).integers(0,255,(680,540,3),dtype='uint8')
    small=(120,135,48,60)
    guest=(180,130,205,230)
    plan=[(small,G.portrait_core(im,small).copy())]
    good=G.live_guest(im,[guest,small],plan,lambda *args:.8,.45)
    assert good==[guest]
    for people in ([small],[],[guest,(160,141,48,60)],[guest,small,guest],[(140,130,90,130),small]):
        with pytest.raises(ValueError):G.live_guest(im,people,plan,lambda *args:.8,.45)
    with pytest.raises(ValueError):G.live_guest(im,[guest,small],plan,lambda *args:.44,.45)
    with pytest.raises(ValueError):G.live_guest(255-im,[guest,small],plan,lambda *args:.8,.45)


def test_size_variation_needs_a_current_primary_match_and_continuous_shot():
    from live_tracking import verified_size_dip
    good=dict(face=(30,60,94,145),primary=.55,threshold=.363,detected_count=1,
              fps=30,streak=5,locked=True,cut=False)
    assert verified_size_dip(**good)
    for change in (dict(face=(30,60,75,111)),dict(face=(30,60,96,124)),dict(primary=.449),
                   dict(threshold=.6),dict(detected_count=2),dict(streak=30),dict(locked=False),dict(cut=True)):
        assert not verified_size_dip(**{**good,**change})


def test_equal_pane_needs_seam_and_independent_single_target_in_both_observations():
    import numpy as np
    import guest_panel as G
    im=np.full((1200,700,3),152,dtype='uint8')
    im[:,348:353]=20
    a=(40,310,221,262)
    b=(480,428,118,135)
    def inspect(image=im,full=.61,host=.12,local=.58,box=(130,429,118,135)):
        values=iter([[(a,host),(b,full)],[(a,host)],[(box,local)]])
        return G.paired_guest(image,lambda fr:next(values),.363)
    assert inspect()==(1,list(b),.58)
    for change in [dict(image=np.full_like(im,150)),dict(host=.52),dict(full=.44),
                   dict(local=.43),dict(box=(80,400,118,135)),dict(box=(130,430,85,135))]:
        assert not inspect(**change)
    assert not G.paired_guest(im,lambda fr:[(a,.75)],.363)


def test_corners_are_cropped_inwards_without_switching_interview_windows():
    from guest_panel import clean_pane
    import pytest
    pane=(800,60,440,520)
    face=(920,180,148,155)
    marks=[(1200/1280,0,1,.4)]
    assert clean_pane(pane,face,1280,720,[])==pane
    assert clean_pane(pane,face,1280,720,marks)==(800,60,396,520)
    assert clean_pane(pane,face,1280,720,[(0,0,1,100/720)])==(800,104,440,476)
    with pytest.raises(ValueError):
        clean_pane(pane,face,1280,720,[(.6,.29,.82,.7)])


def test_sparse_background_evidence_requires_a_fixed_textured_patch_even_when_undetected():
    import numpy as np
    import pytest
    import guest_panel as G
    im=np.random.default_rng(14).integers(0,255,size=(440,400,3),dtype='uint8')
    small=(25,66,34,42)
    guest=(105,98,121,165)
    ref=G.fixed_patch([im]*13,small)
    assert ref is not None
    assert G.fixed_patch([im]*12+[255-im],small) is None
    assert G.fixed_patch([im*0]*13,small) is None
    plan=G.BackgroundPlan()
    plan.append((small,ref));plan.sparse.append((small,ref))
    assert G.live_guest(im,[guest],plan,lambda *_:.68,.363)==[guest]
    with pytest.raises(ValueError):
        G.live_guest(255-im,[guest],plan,lambda *_:.68,.363)


def test_panel_identity_support_requires_two_separated_direct_observations():
    import guest_panel as G
    anchors=[(10,.55,'left'),(85,.58,'right')]
    def verify(direct=.41,bank=anchors,cross=.71,match=.66):
        return G.corroboration(direct,.363,'frame',bank,lambda a,b:match if b=='frame' else cross,30)
    assert verify()['anchors']==[10,85]
    assert not verify(direct=.35) and not verify(direct=float('nan'))
    assert not verify(bank=anchors[:1])
    assert not verify(bank=[anchors[0],(69,.65,'right')])
    assert not verify(bank=[anchors[0],(90,.48,'right')])
    assert not verify(cross=1.) and not verify(cross=.53) and not verify(match=.58)
    assert not G.confirmed(None,(5,5,75,110),lambda *_:.41,.363,lambda *_:True)


def test_native_dual_portrait_requires_the_same_active_side_six_times(monkeypatch):
    import guest_panel as G
    import numpy as np
    class Reader:
        def read(self):return True,np.zeros((1280,720,3),dtype='uint8')
        def set(self,key,n):self.last=n
    cap=Reader()
    def check(seq):
        sides=iter(seq)
        monkeypatch.setattr(G,'paired_guest',lambda *_:(next(sides),[516,418,105,148],.61))
        result=G.dual_portrait(cap,45,900,None,None,.363)
        assert cap.last==45
        return result
    assert check([1]*6)==(368,292,344,466)
    assert not check([1]*5+[0])


def test_rendered_extra_needs_verified_source_box_and_matching_stationary_pixels():
    import portrait_replay as R
    from guest_panel import portrait_core
    import numpy as np
    source=dict(passed=True,frames=100,decoded_frames=100,encoded_frames=100,framing=dict(
        fixed_panel=dict(verified_frames=100,output_size=[680,752],active_size=[580,640],
                         detection_area=[800,90,458,478],crop=[800,110,400,440]),
        static_portrait=dict(reverified_frames=100,boxes=[[98,69,35,41]])))
    boxes=R.projected_portraits(source,100,(680,752))
    assert boxes==[(192,71,51,60)]
    assert not R.projected_portraits(source,101,(680,752))
    assert not R.projected_portraits(dict(source,passed=False),100,(680,752))
    im=np.random.default_rng(4).integers(0,255,(752,680,3),dtype='uint8')
    guest=(255,153,190,260)
    ref={boxes[0]:portrait_core(im,boxes[0]).copy()}
    def run(image,extras,patches=ref):
        return R.photograph_only(image,[guest,*extras],boxes,patches,set())
    assert run(im,boxes)
    assert not run(255-im,boxes)
    assert not run(im,[(202,75,51,60)])
    assert not run(im,boxes,{})
    assert not run(im,boxes+boxes)


def test_caption_fit_never_recrops_panels_or_incomplete_shots(tmp_path):
    import pytest
    from guest_panel import clear_caption_band
    region=dict(width=680,height=752,x=20,y=256)
    d=dict(passed=True,frames=80,decoded_frames=80,encoded_frames=80,matched_ratio=.9)
    for update in [dict(framing=dict(fixed_panel={'verified_frames':80})),dict(passed=False),
                   dict(encoded_frames=79),dict(matched_ratio=.7),dict(mode='interview'),
                   dict(framing=dict(caption_fit=dict(active_size=[680,640])))]:
        with pytest.raises(ValueError,match='字幕带'):
            clear_caption_band(tmp_path/'in.mp4',tmp_path/'out.mp4',dict(d,**update),region,888)

def test_pose_changes_need_both_references_and_never_promote_a_weak_frame():
    from guest_panel import PoseInterval
    bank=PoseInterval(30,1000,lambda a,b:.81)
    box=(24,10,105,120)
    assert not bank.observe(0,box,.33,0,False,True)
    assert not bank.observe(1,box,.59,1,False,False)
    assert bank.observe(2,box,.28,2,False,True)
    assert bank.observe(3,box,.32,3,False,True)
    assert not bank.proof
    assert not bank.observe(4,box,.62,4,False,False)
    bank.finish()
    assert [p['frame'] for p in bank.proof]==[2,3]
    assert all(p['anchors']==[1,4] for p in bank.proof)


@pytest.mark.parametrize('case',('cut','miss','jump','vector','end','drift','late','duplicate','tiny','invalid','one_side'))
def test_no_pose_recovery_on_switch_or_missing_evidence(case):
    from guest_panel import PoseInterval
    def match(a,b):
        if case=='vector' and (a,b)==(2,3):return .33
        if case=='drift' and (a,b)==(1,4):return .42
        if case=='duplicate' and (a,b)==(1,4):return 1.
        if case=='one_side' and (a,b)==(4,2):return .43
        return .83
    bank=PoseInterval(30,1000,match)
    box=(2,5,100,140)
    bank.observe(1,box,.56,1,False,False)
    assert bank.observe(2,box,.28,2,False,True)
    with pytest.raises(ValueError,match='双侧'):
        if case=='end':bank.finish()
        other={'miss':None,'jump':(99,85,104,134),'tiny':(2,5,72,100)}.get(case,box)
        bank.observe(3,other,float('nan') if case=='invalid' else .42,3,case=='cut',False)
        if case=='late':
            for j in range(4,26):bank.observe(j,box,.47,j,False,False)
        bank.observe(4,box,.56,4,False,False)


def test_pose_evidence_is_limited_to_one_percent_and_one_third_second_total():
    from guest_panel import PoseInterval
    for total,fps,limit in [(310,30,3),(5000,24,8)]:
        bank=PoseInterval(fps,total,lambda a,b:.85)
        box=(2,3,120,135)
        bank.observe(0,box,.61,0,False,False)
        for n in range(1,limit+1):
            assert bank.observe(n,box,.32,n,False,True)
        assert not bank.observe(limit+1,box,.32,limit+1,False,True)
