"""Offline, event-level analysis. Run with Python, NumPy and OpenCV."""
from pathlib import Path
import csv, json
from collections import Counter
import numpy as np
import cv2

out = Path(__file__).resolve().parent
data = out.parent / 'csi-lab/data'
cv2.setNumThreads(1)
def rows(p):
    with p.open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))
def save(name, records):
    with (out/name).open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)

def read_run(p,t0):
    host=[]; amp=[]; seq=[]; bad=[]; other=0
    with (p/'csi.jsonl').open() as f:
        for line in f:
            r=json.loads(line);t=(r['host_ns']-t0)/1e9
            if not r['raw'].startswith('CSI_DATA,'):
                other+=1;continue
            try:
                fields=next(csv.reader([r['raw']],strict=True))
                arr=json.loads(fields[-1])
                if len(fields)!=25 or int(fields[16])!=11 or int(fields[-3])!=128 or len(arr)!=128 or not all(type(v)==int for v in arr):raise ValueError()
                packet=int(fields[1])
            except (ValueError,IndexError,csv.Error):
                bad.append(t);continue
            seq.append(packet);host.append(t);amp.append(arr[4:])
    a=np.asarray(amp,dtype=np.float32);a=np.hypot(a[:,::2],a[:,1::2]);t=np.asarray(host)
    assert np.all(np.diff(t)>0)
    fr=rows(p/'external.frames.csv');vt=np.array([(int(r['host_ns'])-t0)/1e9 for r in fr])
    assert np.all(np.diff(vt)>0) and all(int(r['frame_id'])==i for i,r in enumerate(fr))
    cap=cv2.VideoCapture(str(p/'external.avi'));vid=[]
    for i in range(len(vt)):
        if not cap.grab():raise RuntimeError(f'{p}: truncated video')
        if i%6==0:
            ok,img=cap.retrieve();assert ok
            vid.append(cv2.cvtColor(cv2.resize(img,(96,72),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY))
    assert not cap.grab();cap.release()
    return t,a,np.array(seq),np.array(bad),vt,vt[::6],np.array(vid)
csi_keys=['csi_action_p95','csi_post','csi_action_step95','csi_post_step']
video_keys=['motion_p95','scene_post','brightness_delta','left_right_delta']

def features(t, a, ts, v, post_end):
    pre=(t>=5)&(t<18)
    ref=np.median(a[pre],axis=0);use=ref>1
    c=np.abs(a[:,use]-ref[use]).mean(axis=1)
    step=np.abs(np.diff(a[:,use],axis=0)).mean(axis=1)
    v=v.astype(np.float32);vr=np.median(v[(ts>=5)&(ts<18)],axis=0)
    diff=np.abs(v-vr);scene=diff.mean(axis=(1,2))
    motion=np.abs(np.diff(v,axis=0)).mean(axis=(1,2))
    action=(ts>=20)&(ts<35);post=(ts>=38)&(ts<post_end)
    ac=(t>=20)&(t<35);pc=(t>=38)&(t<post_end)
    feat=[np.percentile(c[ac],95),np.median(c[pc]),np.percentile(step[ac[1:]],95),np.median(step[pc[1:]]),
          np.percentile(motion[action[1:]],95),np.median(scene[post]),np.median(v[post].mean(axis=(1,2)))-vr.mean(),
          np.median(diff[post,:,:48].mean(axis=(1,2))-diff[post,:,48:].mean(axis=(1,2)))]
    return dict(zip(csi_keys + video_keys,feat)), c, step, vr, scene, motion


def nearest_profile(record, training, classes):
    result = {}
    for name, keys in [('CSI', csi_keys), ('영상', video_keys), ('결합', csi_keys + video_keys)]:
        training_x = np.array([[s[k] for k in keys] for s in training])
        scale = training_x.std(axis=0)
        scale[scale < 1e-6] = 1
        centers = np.array([np.median([x for s,x in zip(training,training_x)
                                       if s['condition'] == label],axis=0) for label in classes])
        distance = np.mean(np.abs((centers - [record[k] for k in keys])/scale),axis=1)
        result[name] = classes[np.argmin(distance)]
    return result


def window_summary(t, vt, ts, csi_delta, csi_step, video, reference, scene, motion, bad, end, seconds):
    # All samples end strictly before the decision. Neither the condition nor the file name enters this summary.
    begin = end - seconds
    packets = (t >= begin) & (t < end)
    frames = (ts >= begin) & (ts < end)
    arrivals = vt[(vt >= begin) & (vt < end)]
    raw_frames = video[frames].astype(np.float32)
    offsets = raw_frames - reference
    delta = abs(offsets)
    return {
        'rx_rate_hz': packets.sum()/seconds,
        'rx_max_gap_ms': 1000*np.diff(np.r_[begin, t[packets], end]).max(),
        'malformed_csi': int(((bad >= begin) & (bad < end)).sum()),
        'frame_rate_hz': len(arrivals)/seconds,
        'frame_max_gap_ms': 1000*np.diff(np.r_[begin, arrivals, end]).max(),
        'csi_reference_difference': np.median(csi_delta[packets]),
        'csi_packet_step': np.median(csi_step[packets[1:]]),
        'motion_p95': np.percentile(motion[frames[1:]],95),
        'scene_reference_difference': np.median(scene[frames]),
        'brightness_change': np.median(offsets.mean(axis=(1,2))),
        'left_minus_right_change': np.median(delta[:,:,:48].mean(axis=(1,2)) - delta[:,:,48:].mean(axis=(1,2))),
    }


def recent_exceedance(t, ts, csi_delta, scene, end, threshold):
    # Compare a trailing 10 s window every 0.5 s after completion of the event reference at 18 s.
    duration = 0.0
    for cutoff in np.arange(18.5, end+0.25, 0.5):
        csi_now = np.median(csi_delta[(t >= cutoff-10) & (t < cutoff)])
        video_now = np.median(scene[(ts >= cutoff-10) & (ts < cutoff)])
        duration = duration + 0.5 if csi_now > threshold[0] or video_now > threshold[1] else 0.0
    return duration


def blocks(p,seconds):
    first=int(rows(p/'external.frames.csv')[0]['host_ns'])
    t,a,seq,bad,vt,ts,v=read_run(p,first)
    pre=(t>=0)&(t<20);ref=np.median(a[pre],axis=0);use=ref>1
    vr=np.median(v[ts<20],axis=0)
    c=np.abs(a[:,use]-ref[use]).mean(axis=1);g=np.abs(v-vr).mean(axis=(1,2))
    return np.array([[np.median(c[(t>=i)&(t<i+10)]),np.median(g[(ts>=i)&(ts<i+10)])] for i in range(20,seconds-9,10)])


def main():
    pilot=blocks(next((data/'pilot').glob('baseline_*')),1200)
    test=blocks(next((data/'main').glob('normal_continuous_*')),1800)
    threshold=np.percentile(pilot,99,axis=0);flags=test>threshold
    al=[]
    for k,b in [('CSI',flags[:,0]),('영상',flags[:,1]),('결합_OR',np.any(flags,axis=1))]:
        count=int(np.sum(b & ~np.r_[False,b[:-1]]))
        al.append(dict(method=k,calibration_blocks=len(pilot),test_blocks=len(test),observed_seconds=len(test)*10,
                       csi_threshold=threshold[0],video_threshold=threshold[1],flagged_blocks=int(b.sum()),alarms=count,per_hour=count*3600/(len(test)*10)))
    save('normal_alarms.csv',al)
    print(al,flush=True)

    records=[]; ph=[]; states=[]; heldout=[]
    common=['정상','보행 후 복귀','의자 배치 변경']
    for sched in rows(data/'main/trial_order.csv'):
        n=int(sched['사건 번호']);folders=[]
        for p in sorted((data/'main').glob(f'event_{n:02d}_*')):
            rev=p/'review.json'
            if rev.exists() and json.loads(rev.read_text()).get('status')=='분석 제외':continue
            folders.append(p)
        assert len(folders)==1
        p=folders[0]; cues=rows(p/'cues.csv');t0=int(cues[0]['host_ns'])
        t,a,seq,bad,vt,ts,v=read_run(p,t0)
        assert vt[0]<=0 and vt[-1]>=80 and t[0]<=0 and t[-1]>=80
        in_event=(t>=0)&(t<80)
        event_features,c,step,vr,scene,motion=features(t,a,ts,v,60)
        cutoff=60.0
        summary={'event':n,'cutoff_s':cutoff,
                 'recent_exceedance_s':recent_exceedance(t,ts,c,scene,cutoff,threshold)}
        for length in (10,30):
            window=window_summary(t,vt,ts,c,step,v,vr,scene,motion,bad,cutoff,length)
            summary.update({f'{k}_{length}s':value for k,value in window.items()})
        states.append(summary)
        # Match the shorter walking pilot: both collections use [38,55) s for this secondary check.
        if sched['조건'] in common:
            heldout_features=features(t,a,ts,v,55)[0]
            heldout.append(dict(event=n,condition=sched['조건'],repeat=int(sched['조건 내 회차']),**heldout_features))
        rec=dict(event=n,condition=sched['조건'],repeat=int(sched['조건 내 회차']),folder=p.name,
                 valid=int(in_event.sum()),bad=int(((bad>=0)&(bad<80)).sum()),rate=in_event.sum()/80,
                 seq_skips=int(np.maximum(np.diff(seq[in_event])-1,0).sum()),max_gap_ms=np.diff(t[in_event]).max()*1e3,
                 frames=len(vt[(vt>=0)&(vt<80)]),max_frame_gap_ms=np.diff(vt[(vt>=0)&(vt<80)]).max()*1e3)
        rec.update(event_features);records.append(rec)
        # Frame differences summarize observed motion. They do not establish a person's exit time.
        mtime=ts[1:];thr=max(1.5,float(np.percentile(motion[(mtime>=5)&(mtime<18)],99)*3))
        r={'event':n,'motion_threshold':thr}
        for key,l,h in [('action',18,38),('restore',63,80)]:
            hits=mtime[(mtime>=l)&(mtime<h)&(motion>thr)]
            r[key+'_first_motion_s']=round(hits[0],2) if len(hits) else ''
            r[key+'_last_motion_s']=round(hits[-1],2) if len(hits) else ''
        ph.append(r)
    save('events.csv',records)
    save('motion_times.csv',ph)
    save('decision_windows.csv',states)
    classes = list(dict.fromkeys(r['condition'] for r in records))
    pred = []
    for r in records:
        training = [s for s in records if s['repeat'] != r['repeat']]
        guesses = nearest_profile(r, training, classes)
        pred.append(dict(event=r['event'],condition=r['condition'],repeat=r['repeat'],**guesses))
    save('predictions.csv',pred)

    pilot_labels={'정상':'정상','보행':'보행 후 복귀','의자 이동':'의자 배치 변경'}
    training=[]
    accepted=json.loads((data/'pilot'/'accepted_trials.json').read_text(encoding='utf-8'))
    for trial in accepted:
        folder=data/'pilot'/trial['folder']
        if json.loads((folder/'review.json').read_text(encoding='utf-8'))['status'] != '성공':
            raise ValueError(f'Pilot trial is not accepted: {folder}')
        file=folder/'cues.csv'
        start=int(rows(file if file.exists() else folder/'external.frames.csv')[0]['host_ns'])
        t,a,_,_,vt,ts,v=read_run(folder,start)
        assert vt[0]<=5 and vt[-1]>=55 and t[0]<=5 and t[-1]>=55
        training.append(dict(condition=pilot_labels[trial['condition']],**features(t,a,ts,v,55)[0]))
    assert len(training)==6 and len(heldout)==15
    assert all(sum(r['condition']==label for r in training)==2 for label in common)
    assert all(sum(r['condition']==label for r in heldout)==5 for label in common)
    cross_session=[dict(event=r['event'],condition=r['condition'],repeat=r['repeat'],
                        **nearest_profile(r,training,common)) for r in heldout]
    save('pilot_to_main_predictions.csv',cross_session)
    for name,results in [('본 실험 5조건 교차검증',pred),('예비 학습·본 실험 3조건 평가',cross_session)]:
        print(name,[(k,sum(r[k]==r['condition'] for r in results)) for k in ('CSI','영상','결합')],flush=True)


if __name__ == '__main__':
    main()
