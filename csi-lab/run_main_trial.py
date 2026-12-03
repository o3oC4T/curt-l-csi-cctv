import csv
import json
import subprocess
import sys
import time
import winsound
from pathlib import Path
from datetime import datetime

root = Path(__file__).resolve().parent
with (root/'data'/'main'/'trial_order.csv').open(encoding='utf-8-sig', newline='') as f:
    schedule = list(csv.DictReader(f))
event = int(sys.argv[1])
if not 1 <= event <= len(schedule):
    raise ValueError("Event number outside schedule")
condition = schedule[event-1]['조건']
time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 10)
folder = root/'data'/'main'/datetime.now().strftime(f'event_{event:02d}_%Y%m%d_%H%M%S')
folder.mkdir(parents=True)
(folder / "protocol.json").write_text(json.dumps(dict(event=event,condition=condition,event_seconds=80),ensure_ascii=False), encoding="utf-8")
print(folder, flush=True)
def launch(name, args, ready):
    p = subprocess.Popen([sys.executable, str(root/name), *args], stdout=subprocess.PIPE, text=True)
    for line in p.stdout:
        if ready in line:
            return p
    raise RuntimeError(f'{name} failed before start')
rx = launch('record.py',['COM6',str(folder/'csi.jsonl'),'--seconds','84'],'First CSI')
cam = launch('record_camera.py',[str(folder/'external.avi'),'--seconds','81'],'Camera recording started')
if len(sys.argv) > 3:
    target = int(sys.argv[3])
    time.sleep(max(0, (target - time.perf_counter_ns()) / 1e9))
t = time.perf_counter_ns()
with (folder/'cues.csv').open('x',newline='') as f:
    w = csv.writer(f)
    w.writerow(['cue','host_ns'])
    cues = [
        (0, 'start', (440, 660, 990), 150),
        (20, 'condition_start', (1000,), 400),
        (35, 'exit_deadline', (550, 550), 140),
        (65, 'restore_start', (850,), 140),
        (80, 'event_end', (990, 780, 600, 440), 150),
    ]
    for sec, label, notes, duration_ms in cues:
        time.sleep(max(0, (t + sec * 10**9 - time.perf_counter_ns()) / 1e9))
        w.writerow([label, time.perf_counter_ns()])
        f.flush()
        for i, frequency in enumerate(notes):
            if i:
                time.sleep(0.09)
            winsound.Beep(frequency, duration_ms)
        print(label,flush=True)
assert cam.wait()==0 and rx.wait()==0
