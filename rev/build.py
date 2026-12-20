from pathlib import Path
import subprocess,cv2
from check import sha
from guest_panel import extend
from portrait_replay import move_ass
import presentation as pres
import produce_cn as p
cv2.setNumThreads(2)
source=Path('/tmp/source/video.mp4')
assert sha(source)=='227ddc7f1ae6b1aa9b041360c325c7c3aca0ba89f4354d07b792d18e4b903d67'
assert sha('rev/card.png')=='e0c7783d2508cebb2be224cde0bec7dc890dcf233952378ab539d1bca9f397af'
reg=pres.PORTRAIT_LARGE_LIVE_REGION
move_ass(Path('/tmp/source/subtitles-1.ass'),Path('/tmp/new.ass'),pres.live_card_layout()['subtitle_region'],pres.portrait_review_layout('contrast',reg)['subtitle_region'],'Noto Sans CJK SC')
assert sha('/tmp/new.ass')=='eb441303036cbb28883282e0b353e98bd0bc22bf17332d72e4b4b02a2b4bbbec'
cap=cv2.VideoCapture(str(source))
cap.set(1,18342)
assert round(cap.get(1))==18342
cmd=['ffmpeg','-y','-loglevel','error','-f','rawvideo','-pix_fmt','bgr24','-s','680x752','-r','30','-i','-','-an','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p','/tmp/locked.mp4']
with subprocess.Popen(cmd,stdin=subprocess.PIPE) as enc:
 for i in range(4210):
  ok,f=cap.read()
  assert ok and f.shape[:2]==(750,1334)
  enc.stdin.write(extend(f[200:610,678:960],(440,640),(680,752)).tobytes())
 enc.stdin.close()
 assert enc.wait()==0
cap.release()
cmd=['ffmpeg','-y','-loglevel','error','-loop','1','-framerate','30','-i','rev/card.png','-ss','611.4','-t','140.32','-i',str(source),'-i','/tmp/locked.mp4']
audio=['-af','asetpts=PTS-STARTPTS,highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11','-c:a','aac','-b:a','192k','-ar','48000','-r','30','-t','140.32','-shortest']
p.render_live_card_segment(cmd,reg,'/tmp/new.ass:fontsdir=/tmp/fonts','fade=t=in:st=0:d=0.4,fade=t=out:st=139.92:d=0.4','/tmp/new.mp4',audio,400,'/tmp/plate.mp4')
