import csv,subprocess,sys,time,json
from pathlib import Path
root=Path(__file__).resolve().parent
base=root/'data'/'main'
with (base/'trial_order.csv').open(encoding='utf-8-sig') as f:
    trials=[int(r['사건 번호']) for r in csv.DictReader(f) if r['조건']=='보행 후 복귀']
assert len(trials)==5
target=0
for number in trials:
    if target:
        time.sleep(max(0,(target-time.perf_counter_ns())/1e9-1.5))
    subprocess.run([sys.executable,str(root/'run_main_trial.py'),str(number),'0',str(target)],check=True)
    folder=max(base.glob(f'event_{number:02d}_*'))
    with (folder/'cues.csv').open() as f:
        cues=list(csv.DictReader(f))
    assert cues[-1]['cue']=='event_end'
    target=int(cues[-1]['host_ns'])+5_000_000_000
    p=folder/'protocol.json'
    d=json.loads(p.read_text(encoding='utf-8'))
    d.update(protocol_action='동일 경로 보행 후 35초 이내 퇴장',run_order='보행 후 복귀 5회 연속')
    p.write_text(json.dumps(d,ensure_ascii=False),encoding='utf-8')
