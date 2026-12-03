import argparse
import csv
import time
from pathlib import Path
import cv2
from cv2_enumerate_cameras import enumerate_cameras
 
p = argparse.ArgumentParser()
p.add_argument("output")
p.add_argument("--index", type=int, help="Override automatic USB camera selection")
p.add_argument("--backend", choices=("dshow", "msmf"), help="Override the Windows capture backend for the external USB camera")
p.add_argument("--seconds", type=float, default=100)
p.add_argument("--decision-cutoff", type=Path, help="Save a readable video prefix up to this host timestamp")
p.add_argument("--stop-file", type=Path, help="Finish the recording cleanly when this file appears")
a = p.parse_args()
video = Path(a.output)
frames = video.with_suffix(".frames.csv")
if video.exists() or frames.exists():
    raise FileExistsError("Choose a new output name")
video.parent.mkdir(parents=True, exist_ok=True)
if a.index is None:
    backend_name = a.backend or ("dshow" if a.decision_cutoff else "msmf")
    backend = cv2.CAP_DSHOW if backend_name == "dshow" else cv2.CAP_MSMF
    cameras = [device for device in enumerate_cameras(backend)
               if (device.vid, device.pid) == (0x1908, 0x2311)]
    if len(cameras) != 1:
        raise RuntimeError("Connect one USB2.0 PC CAMERA or specify --index explicitly.")
    camera = cameras[0]
    print(f"Using {camera.name}, index {camera.index}, backend {backend_name}", flush=True)
    cap = cv2.VideoCapture(camera.index, camera.backend)
    if backend_name == "dshow" and cap.isOpened():
        for prop, desired in ((cv2.CAP_PROP_FRAME_WIDTH, 640), (cv2.CAP_PROP_FRAME_HEIGHT, 480),
                              (cv2.CAP_PROP_FPS, 30)):
            current = cap.get(prop)
            if current > 0 and abs(current - desired) > .1:
                cap.set(prop, desired)
else:
    cap = cv2.VideoCapture(a.index)
writer = None
prefix_writer = None
prefix_log = None
try:
    if not cap.isOpened():
        raise RuntimeError("Cannot open camera")
    ok, frame = cap.read()
    stamp = time.perf_counter_ns()
    if not ok:
        raise RuntimeError("Cannot read first frame")
    h, w = frame.shape[:2]
    codec = cv2.VideoWriter_fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(video), codec, 30.0, (w, h))
    if not writer.isOpened():
        raise RuntimeError("Cannot open video writer")
    cutoff = None
    if a.decision_cutoff:
        prefix_dir = video.parent / '.decision-preview'
        prefix_dir.mkdir()
        prefix_writer = cv2.VideoWriter(str(prefix_dir / video.name), codec, 30.0, (w, h))
        if not prefix_writer.isOpened():
            raise RuntimeError("Cannot open decision preview")
        prefix_log = (prefix_dir / frames.name).open('x', newline='', encoding='utf-8')
        prefix_rows = csv.writer(prefix_log)
        prefix_rows.writerow(["frame_id", "host_ns"])
    start, number = stamp, 0
    print(f"Camera recording started ({w}x{h})", flush=True)
    with frames.open("x", newline="", encoding="utf-8") as f:
        log = csv.writer(f)
        log.writerow(["frame_id", "host_ns"])
        while True:
            writer.write(frame)
            log.writerow([number, stamp])
            if prefix_writer is not None:
                if cutoff is None and number % 3 == 0 and a.decision_cutoff.exists():
                    cutoff = int(a.decision_cutoff.read_text(encoding='ascii'))
                if cutoff is None or stamp < cutoff:
                    prefix_writer.write(frame)
                    prefix_rows.writerow([number, stamp])
                else:
                    prefix_writer.release()
                    prefix_writer = None
                    prefix_log.close()
                    (prefix_dir / 'ready').touch()
            number += 1
            if (stamp - start) / 1e9 >= a.seconds or (a.stop_file and number % 4 == 0 and a.stop_file.exists()):
                break
            ok, frame = cap.read()
            stamp = time.perf_counter_ns()
            if not ok:
                raise RuntimeError("Camera frame read failed")
finally:
    cap.release()
    if prefix_writer is not None:
        prefix_writer.release()
    if prefix_log is not None:
        prefix_log.close()
    if writer is not None:
        writer.release()
