"""Capture the 30-minute empty-room main evaluation after the operator is ready."""
import subprocess
import sys
from datetime import datetime
from pathlib import Path

root = Path(__file__).resolve().parent
folder = root / "data" / "main" / datetime.now().strftime("normal_continuous_%Y%m%d_%H%M%S")
folder.mkdir(parents=True, exist_ok=False)
print(folder, flush=True)
with subprocess.Popen([sys.executable, str(root / "record.py"), "COM6",
                       str(folder / "csi.jsonl"), "--seconds", "1820"],
                      stdout=subprocess.PIPE, text=True) as receiver:
    try:
        for line in receiver.stdout:
            print(line.rstrip(), flush=True)
            if line.startswith("First CSI received"):
                break
        else:
            raise RuntimeError("CSI collection stopped before the first packet")
        camera = subprocess.run([sys.executable, str(root / "record_camera.py"),
                                 str(folder / "external.avi"), "--seconds", "1800"],
                                timeout=1830)
        camera.check_returncode()
        if receiver.wait(timeout=40):
            raise RuntimeError("CSI collection failed")
    finally:
        if receiver.poll() is None:
            receiver.terminate()
