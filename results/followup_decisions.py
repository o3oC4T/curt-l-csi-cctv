"""Evaluate the 60-second decision on a closed prefix of each follow-up recording."""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import analyze
import decisions


def read_routing_data():
    training = decisions.load("events.csv")
    for row in training:
        for k in analyze.csi_keys + analyze.video_keys:
            row[k] = float(row[k])
    classes = list(dict.fromkeys(r["condition"] for r in training))
    alarm = decisions.load("normal_alarms.csv")[0]
    return training, classes, (float(alarm["csi_threshold"]), float(alarm["video_threshold"]))


def decision_state(prefix, anchor, routing):
    t, a, _, bad, vt, ts, video = analyze.read_run(prefix, anchor)
    if not (t[0] <= 0 and vt[0] <= 0 and t[-1] > 59.5 and vt[-1] > 59.5):
        raise ValueError("Incomplete 60-second decision prefix")
    feat, c, step, ref, scene, motion = analyze.features(t, a, ts, video, 60)
    training, classes, threshold = routing
    pred = analyze.nearest_profile(feat, training, classes)["결합"]
    state = {
        "판단 시점(시작 후 초)": 60.0, "결합 센서 잠정 분류": pred,
        "구간 특징": {label: round(float(feat[k]),4) for k,label in decisions.EVENT_FIELDS.items()},
        "지금까지 연속 기준 초과(초)": analyze.recent_exceedance(t, ts, c, scene, 60, threshold),
        "기준 초과 판정": {
            "측정": "최근 10초의 기준 차이 중앙값을 0.5초마다 계산. 어느 한 센서라도 해당 임계값을 넘으면 초과.",
            "CSI 임계값": round(threshold[0],4), "영상 임계값": round(threshold[1],4),
        },
        "이번 사건의 직전 정책 조치": "없음", "검토 가능한 추가 관찰 상한(초)": 30,
        "재보정 후 별도 인식 평가": "자료 없음",
    }
    for span in (10,30):
        summary = analyze.window_summary(t, vt, ts, c, step, video, ref, scene, motion, bad, 60, span)
        state[f"최근 {span}초"] = {label: round(float(summary[k]),4) for k,label in decisions.WINDOW_FIELDS.items()}
    return state


def copy_prefix(trial, preview, cutoff):
    destination = preview / "csi.jsonl"
    if destination.is_file():
        return
    deadline = time.monotonic() + 6
    temp = destination.with_suffix(".tmp")
    while time.monotonic() < deadline:
        hit_cutoff = False
        with (trial/"csi.jsonl").open("rb") as src, temp.open("wb") as out:
            for line in src:
                if not line.endswith(b"\n"):
                    break
                if json.loads(line)["host_ns"] >= cutoff:
                    hit_cutoff = True
                    break
                out.write(line)
        if hit_cutoff:
            temp.replace(destination)
            return
        time.sleep(.15)
    raise RuntimeError("CSI did not reach the decision cutoff")


def commit(path, data):
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf-8")
    temp.replace(path)


def phase(trial):
    with (trial/"cues.csv").open(encoding="utf-8") as f:
        return list(csv.DictReader(f))[-1]["cue"]


def infer(trial, routing, key):
    out = trial/"followup_decision.json"
    if out.exists():
        return
    preview = trial/".decision-preview"
    cutoff = int((trial/"decision-cutoff.txt").read_text())
    copy_prefix(trial, preview, cutoff)
    state = decision_state(preview, cutoff - 60_000_000_000, routing)
    number = int(trial.name[:2])
    item = dict(event=number,state=state,fixed=decisions.fixed_action(state))
    body = decisions.request_body(item,"jev-latest")
    request=urllib.request.Request(decisions.API_URL, json.dumps(body,ensure_ascii=False,allow_nan=False).encode("utf-8"),
                                   {"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    start = time.monotonic()
    phase_sent=phase(trial)
    when=dt.datetime.now(dt.timezone.utc).isoformat()
    with urllib.request.urlopen(request,timeout=22) as reply_stream:
        reply=json.load(reply_stream)
    record = dict(event=number,request=body,response=reply,utc=when,elapsed_s=time.monotonic()-start,
                  phase_at_request=phase_sent,phase_at_response=phase(trial),fixed=item["fixed"])
    commit(out, record)
    result=decisions.paired_result(number,item["fixed"],record)
    print(f"{trial.name} {result['fixed']} / {result['jev']} ({record['phase_at_response']})",flush=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("session", type=Path)
    args=p.parse_args()
    key=os.environ.get("TYPESAFE_API_KEY")
    if not key:
        sys.exit("Missing TypeSafe credential")
    routing=read_routing_data()
    failed=set()
    while True:
        for marker in sorted(args.session.glob("*/.decision-preview/ready")):
            trial=marker.parents[1]
            if trial in failed or (trial/"followup_decision.json").exists():
                continue
            try:
                infer(trial,routing,key)
            except Exception as e:
                failed.add(trial)
                print(f"{trial.name}: {type(e).__name__}: {e}",flush=True)
        if any((args.session/k).exists() for k in ("finished.flag","stopped.flag","stop.request")):
            break
        time.sleep(.25)
    if failed:
        raise SystemExit(1)


if __name__=="__main__":
    main()
