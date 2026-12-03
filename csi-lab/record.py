import argparse
import json
import time
from pathlib import Path
import serial
 
p = argparse.ArgumentParser()
p.add_argument("port")
p.add_argument("output")
p.add_argument("--seconds", type=float, default=80)
p.add_argument("--stop-file", type=Path, help="Finish the recording cleanly when this file appears")
a = p.parse_args()
output = Path(a.output)
output.parent.mkdir(parents=True, exist_ok=True)
 
s = serial.Serial()
s.port = a.port
s.baudrate = 921600
s.timeout = 1
s.dtr = False
s.rts = False
s.open()
start = None
opened = time.perf_counter()
try:
    with output.open("x", encoding="utf-8") as f:
        next_check = 0
        while True:
            data = s.readline()
            now = time.perf_counter_ns()
            raw = data.decode("utf-8", errors="replace").rstrip("\r\n")
            if raw:
                f.write(json.dumps({"host_ns": now, "raw": raw}) + "\n")
            if a.stop_file and now >= next_check:
                f.flush()
                if a.stop_file.exists():
                    break
                next_check = now + 250_000_000
            if start is None and raw.startswith("CSI_DATA,"):
                start = now
                print("First CSI received. Start the protocol.", flush=True)
            if start is not None and (now - start) / 1e9 >= a.seconds:
                break
            if start is None and time.perf_counter() - opened > 15:
                raise RuntimeError("No CSI for 15 seconds; check TX/RX/port")
finally:
    s.close()
