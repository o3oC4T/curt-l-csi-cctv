import csv
import subprocess
import sys
import time
import winsound
from pathlib import Path
from datetime import datetime

root = Path(__file__).resolve().parent
time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 15)
folder = root/'data'/'pilot'/datetime.now().strftime(sys.argv[1] + '_%Y%m%d_%H%M%S' if len(sys.argv) > 1 else 'walk_01_%Y%m%d_%H%M%S')
folder.mkdir(parents=True)
print(folder, flush=True)
def launch(name, args, ready):
    p = subprocess.Popen([sys.executable, str(root/name), *args], stdout=subprocess.PIPE, text=True)
    for line in p.stdout:
        if ready in line:
            return p
    raise RuntimeError(f'{name} failed before start')
rx = launch('record.py',['COM6',str(folder/'csi.jsonl'),'--seconds','68'],'First CSI')
cam = launch('record_camera.py',[str(folder/'external.avi'),'--seconds','58'],'Camera recording started')
t = time.perf_counter_ns()
with (folder/'cues.csv').open('x',newline='') as f:
    w = csv.writer(f)
    w.writerow(['cue','host_ns'])
    for sec, label, hz in [(0,'start',660),(20,'walk_start',1000),(35,'walk_end',550),(55,'end',850)]:
        time.sleep(max(0,(t+sec*10**9-time.perf_counter_ns())/1e9))
        w.writerow([label,time.perf_counter_ns()])
        f.flush()
        winsound.Beep(hz,400)
        print(label,flush=True)
assert cam.wait()==0 and rx.wait()==0
