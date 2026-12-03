"""Run the two follow-up conditions with Windows audio and synchronized sensor logs."""
import argparse
import csv
import json
import subprocess
import sys
import time
import winsound
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SECOND = 1_000_000_000
PATTERNS = {
    "start": [(440, 130), (660, 130), (990, 210)],
    "change": [(720, 720)],
    "exit": [(330, 220), (330, 220)],
    "walk": [(1320, 120)],
    "end": [(1046, 150), (784, 150), (587, 150), (392, 300)],
}
CUES = [(0, "start"), (20, "change"), (35, "exit"), (60, "decision"),
        (90, "normal_test"), (105, "walk"), (120, "end")]


def notify(label):
    for n, (frequency, duration) in enumerate(PATTERNS.get(label, ())):
        if n:
            time.sleep(.10)
        winsound.Beep(frequency, duration)


def atomic_text(path, content):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    for attempt in range(10):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(.02)


def state(session, **data):
    payload = dict(local_time=datetime.now().isoformat(timespec="milliseconds"), **data)
    with (session/"status.events.jsonl").open("a",encoding="utf-8") as f:
        f.write(json.dumps(payload,ensure_ascii=False)+"\n")
    print(json.dumps(payload), flush=True)
    try:
        atomic_text(session / "status.json", json.dumps(payload, ensure_ascii=False))
    except PermissionError:
        pass
    if payload["cue"] in ("finished","stopped"):
        (session/(payload["cue"]+".flag")).touch()


def wait_until(target, session, children=()):
    while True:
        if (session/"stop.request").exists():
            raise InterruptedError("Participant requested a stop")
        for process in children:
            if process.poll() is not None:
                raise RuntimeError(f"Sensor process unexpectedly stopped with return code {process.returncode}")
        remaining = (target - time.perf_counter_ns()) / SECOND
        if remaining <= 0:
            return
        time.sleep(min(.2, remaining))


def run_trial(session, condition, repeat, order, target):
    folder = session / f"{order:02d}_{condition}_{repeat:02d}"
    folder.mkdir()
    meta = dict(order=order, condition=condition, repeat=repeat, radio_gap_m=2,
                chair_displacement_m=1 if condition=="chair" else 0, event_seconds=120,
                empty_window_s=[90,105], walk_window_s=[105,120], baseline_s=[5,18],
                calibration_window_s=[60,90], decision_s=60, walk_instruction="one round trip")
    (folder/"protocol.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    stop = folder/"close.capture"
    cutoff = folder/"decision-cutoff.txt"
    specs = [("record.py", ["COM6", str(folder/"csi.jsonl")], "First CSI"),
             ("record_camera.py", [str(folder/"external.avi"), "--decision-cutoff", str(cutoff)], "Camera recording started")]
    children = []
    handles = []
    ready_files = []
    try:
        for script, args, message in specs:
            logfile = folder/(script.replace(".py", ".log"))
            log = logfile.open("xb")
            handles.append(log)
            children.append(subprocess.Popen([sys.executable, str(ROOT/script), *args, "--seconds", "165",
                                               "--stop-file", str(stop)], stdout=log, stderr=subprocess.STDOUT))
            ready_files.append((logfile,message))
        deadline = time.perf_counter() + 23
        while not all(marker in path.read_text(encoding="ascii",errors="replace") for path,marker in ready_files):
            wait_until(time.perf_counter_ns() + 100_000_000, session, children)
            if time.perf_counter() >= deadline:
                raise TimeoutError("CSI or camera did not arm in time")
        wait_until(target, session, children)
        anchor = time.perf_counter_ns()
        first_actual = None
        with (folder/"cues.csv").open("x", encoding="utf-8", newline="") as cue_file:
            rows = csv.writer(cue_file)
            rows.writerow(["cue", "host_ns", "scheduled_seconds"])
            for seconds, label in CUES:
                wait_until(anchor+seconds*SECOND, session, children)
                stamp = time.perf_counter_ns()
                if first_actual is None:
                    first_actual = stamp
                    anchor = first_actual
                    atomic_text(cutoff, str(anchor + 60*SECOND))
                rows.writerow([label,stamp,seconds])
                cue_file.flush()
                state(session, order=order, condition=condition, repeat=repeat, cue=label, host_ns=stamp)
                notify(label)
        return anchor + 120*SECOND
    finally:
        stop.touch()
        for proc in children:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)
        for handle in handles:
            handle.close()
        if sys.exc_info()[0] is None and any(proc.returncode for proc in children):
            raise RuntimeError("A recorder returned a failure after the final cue")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("session", type=Path)
    p.add_argument("--countdown", type=int, default=20)
    p.add_argument("--gap", type=int, default=15, help="Seconds from the end cue to the next start cue")
    p.add_argument("--order", type=int, nargs="+", default=list(range(1,11)))
    args=p.parse_args()
    if not all(1<=n<=10 for n in args.order) or len(set(args.order))!=len(args.order):
        p.error("Trial numbers must be distinct and between 1 and 10")
    session=args.session
    session.mkdir(exist_ok=True, parents=True)
    state(session, cue="countdown", countdown=args.countdown, order=args.order)
    target=time.perf_counter_ns()+args.countdown*SECOND
    try:
        previous=None
        for number in args.order:
            condition,repeat=("chair",number) if number<=5 else ("light",number-5)
            if previous and previous!=condition:
                target += 15*SECOND
                state(session, cue="switch", next_condition=condition)
            wait_until(target-4*SECOND,session)
            end=run_trial(session,condition,repeat,number,target)
            target=end+args.gap*SECOND
            previous=condition
        state(session,cue="finished", recorded=len(args.order))
    except BaseException as e:
        state(session,cue="stopped", error=str(e))
        raise


if __name__=="__main__":
    main()
