"""Fit a two-class recognizer on the accepted pilots, then score separate 15 s test windows."""
import argparse
import datetime as dt
import json
from pathlib import Path

import numpy as np

import analyze
from followup_decisions import read_routing_data

MODEL = analyze.out / "followup_recognition_model.json"
FEATURES = ["csi_reference_p95", "csi_step_p95", "video_reference_p95", "video_step_p95"]
LABELS = ["empty", "walk"]


def load_run(folder):
    cues = folder / "cues.csv"
    source = cues if cues.exists() else folder / "external.frames.csv"
    anchor = int(analyze.rows(source)[0]["host_ns"])
    return analyze.read_run(folder, anchor)


def blank_reference(run, start, end):
    t, a, _, _, _, ts, v = run
    csi = np.median(a[(t>=start)&(t<end)],axis=0)
    image = np.median(v[(ts>=start)&(ts<end)],axis=0).astype(np.float32)
    return csi, image


def measurements(run, reference, start, end):
    t, a, _, _, _, ts, v = run
    csi, image = reference
    use = csi > 1
    amp = a[(t>=start)&(t<end)][:,use]
    vid = v[(ts>=start)&(ts<end)].astype(np.float32)
    if not use.any() or min(len(amp),len(vid)) < 2:
        raise ValueError("Too few measurements in the requested window")
    return [np.abs(amp-csi[use]).mean(axis=1), np.abs(np.diff(amp,axis=0)).mean(axis=1),
            np.abs(vid-image).mean(axis=(1,2)),np.abs(np.diff(vid,axis=0)).mean(axis=(1,2))]


def vector(run, reference, start, end):
    return [float(np.percentile(x,95)) for x in measurements(run,reference,start,end)]


def fit_model():
    accepted=json.loads((analyze.data/"pilot"/"accepted_trials.json").read_text(encoding="utf-8"))
    records=[]
    for trial in accepted:
        if trial["condition"] not in ("정상","보행"):
            continue
        folder=analyze.data/"pilot"/trial["folder"]
        if json.loads((folder/"review.json").read_text(encoding="utf-8"))["status"]!="성공":
            raise ValueError("Unaccepted training trial")
        run=load_run(folder)
        reference=blank_reference(run,5,18)
        records.append(dict(folder=trial["folder"],label="walk" if trial["condition"]=="보행" else "empty",
                            features=vector(run,reference,20,35)))
    if [sum(r["label"]==c for r in records) for c in LABELS]!=[2,2]:
        raise ValueError("Expected two training trials per class")
    values=np.array([r["features"] for r in records])
    centers=[np.median([r["features"] for r in records if r["label"]==c],axis=0).tolist() for c in LABELS]
    scale=values.std(axis=0)
    scale[scale<1e-6]=1
    _,_,alarm=read_routing_data()
    model=dict(created_utc=dt.datetime.now(dt.timezone.utc).isoformat(),features=FEATURES,labels=LABELS,
               centers=centers,scale=scale.tolist(),training=records,alarm_thresholds=list(alarm),
               calibration_quality=dict(min_csi_hz=70,min_video_hz=20,max_gap_seconds=.5,max_malformed=0),
               source_reference_seconds=[5,18],conditional_reference_seconds=[60,90],
               evaluation_windows_seconds=[[90,105],[105,120]],
               policy={
                   "관찰 유지":"Keep the original reference.",
                   "추가 관찰":"Observe 30 s and reroute with the same frozen five-way classifier. Use the 20–35 s action and 68–90 s post-action windows. Only a recalibration-review result can trigger a reference update.",
                   "기준 재보정 검토":"Use the new empty reference only if each block passes reception quality and one sensor exceeds its original alarm threshold in all three disjoint 10 s blocks.",
                   "재학습 검토":"Flag for independent retraining, keep the initial recognizer; no training on test windows.",
               })
    with MODEL.open("x",encoding="utf-8") as f:
        json.dump(model,f,ensure_ascii=False,allow_nan=False,indent=2)
    print(f"Frozen pilot model from {len(records)} accepted trials",flush=True)


def predict(run, reference, span, model):
    x=vector(run,reference,*span)
    distance=np.abs((np.array(model["centers"])-x)/model["scale"]).mean(axis=1)
    return model["labels"][int(np.argmin(distance))]


def quality(run,start,end):
    t, _, _, bad, vt, _, _ = run
    packets=t[(t>=start)&(t<end)]
    frames=vt[(vt>=start)&(vt<end)]
    return dict(rx_hz=len(packets)/(end-start),video_hz=len(frames)/(end-start),
                rx_max_gap=float(np.diff(np.r_[start,packets,end]).max()),
                video_max_gap=float(np.diff(np.r_[start,frames,end]).max()),
                malformed=int(((bad>=start)&(bad<end)).sum()))


def quality_passed(actual,limits):
    return (actual["rx_hz"]>=limits["min_csi_hz"] and actual["video_hz"]>=limits["min_video_hz"]
            and actual["rx_max_gap"]<=limits["max_gap_seconds"] and actual["video_max_gap"]<=limits["max_gap_seconds"]
            and actual["malformed"]<=limits["max_malformed"])


def reassess(run,routing):
    # The original event method summarizes the post-action 22 s at [38,60). Reuse it on [68,90).
    t,a,_,_,_,ts,v=run
    keep=(t<38)|((t>=68)&(t<90))
    visible=(ts<38)|((ts>=68)&(ts<90))
    model_t=t[keep].copy()
    model_vt=ts[visible].copy()
    model_t[model_t>=68]-=30
    model_vt[model_vt>=68]-=30
    feat=analyze.features(model_t,a[keep],model_vt,v[visible],60)[0]
    training, classes, _=routing
    return analyze.nearest_profile(feat,training,classes)["결합"]


def trial_result(folder,model,routing):
    run=load_run(folder)
    cues=analyze.rows(folder/"cues.csv")
    schedule=[(0,"start"),(20,"change"),(35,"exit"),(60,"decision"),(90,"normal_test"),(105,"walk"),(120,"end")]
    if [(int(c["scheduled_seconds"]),c["cue"]) for c in cues]!=schedule:
        raise ValueError("Incomplete cue sequence")
    anchor=int(cues[0]["host_ns"])
    cue_error=max(abs((int(c["host_ns"])-anchor)/1e9-s) for c,(s,_) in zip(cues,schedule))
    if not (run[0][0]<=0<120<=run[0][-1] and run[4][0]<=0<120<=run[4][-1]):
        raise ValueError("Sensors do not cover the full trial")
    before=blank_reference(run,5,18)
    after=blank_reference(run,60,90)
    block_checks=[quality(run,s,s+10) for s in (60,70,80)]
    levels=[]
    for s in (60,70,80):
        csi,_,image,_=measurements(run,before,s,s+10)
        levels.append([float(np.median(csi)),float(np.median(image))])
    persistent=bool(np.any(np.all(np.asarray(levels)>model["alarm_thresholds"],axis=0)))
    gate=persistent and all(quality_passed(q,model["calibration_quality"]) for q in block_checks)
    data=json.loads((folder/"followup_decision.json").read_text(encoding="utf-8"))
    jev=data["response"]["answers"]["action"]["choice"]
    fixed=data["fixed"]
    routing_90=reassess(run,routing) if "추가 관찰" in (jev,fixed) else None
    predictions={}
    for policy,choice in [("no_action","관찰 유지"),("fixed",fixed),("jev",jev)]:
        update=gate and (choice=="기준 재보정 검토" or (choice=="추가 관찰" and routing_90=="의자 배치 변경"))
        ref=after if update else before
        predictions[policy]=dict(action=choice,updated=update,
                                 predictions=[predict(run,ref,span,model) for span in model["evaluation_windows_seconds"]])
    t,a,seq,bad,vt,ts,v=run
    packets=(t>=0)&(t<120)
    packet_seq=seq[packets]
    quality_all=quality(run,0,120)
    return dict(trial=folder.name,quality=quality_all,packets=int(packets.sum()),frames=int(((vt>=0)&(vt<120)).sum()),
                full_quality_passed=quality_passed(quality_all,model["calibration_quality"]),
                cue_max_error_s=cue_error,seq_skips=int(np.maximum(np.diff(packet_seq)-1,0).sum()),
                calibration_blocks=block_checks,calibration_levels=levels,persistent=persistent,gate=gate,
                reclassification_at_90=routing_90,jev_response_phase=data["phase_at_response"],
                predictions=predictions)


def main():
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fit",action="store_true")
    group.add_argument("--trial",type=Path)
    group.add_argument("--original",action="store_true")
    args=parser.parse_args()
    if args.fit:
        fit_model()
        return
    model=json.loads(MODEL.read_text(encoding="utf-8"))
    if args.original:
        original=[]
        for row in analyze.rows(analyze.out/"events.csv"):
            if row["condition"] not in ("정상","보행 후 복귀"):
                continue
            run=load_run(analyze.data/"main"/row["folder"])
            label="empty" if row["condition"]=="정상" else "walk"
            original.append(dict(folder=row["folder"],label=label,predicted=predict(run,blank_reference(run,5,18),(20,35),model)))
        target=MODEL.with_name("followup_original_test.json")
        result=original
    else:
        result=trial_result(args.trial,model,read_routing_data())
        target=args.trial/"followup_evaluation.json"
    tmp=target.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf-8")
    tmp.replace(target)
    print(target)


if __name__=="__main__":
    main()
