"""Run a short CSI-only link check and discard the test capture."""
import argparse
import csv
import json
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("port")
parser.add_argument("--seconds", type=float, default=12)
args = parser.parse_args()
if args.seconds <= 0:
    parser.error("--seconds must be positive")
base = Path(__file__).resolve().parent
setup = base / "data" / "setup"
setup.mkdir(exist_ok=True, parents=True)
with tempfile.TemporaryDirectory(dir=setup) as test_dir:
    path = Path(test_dir) / "link.jsonl"
    subprocess.run([sys.executable, str(base / "record.py"), args.port, str(path),
                    "--seconds", str(args.seconds)], check=True, timeout=args.seconds + 25)
    stamps = []
    lengths = Counter()
    flags = Counter()
    channels = Counter()
    invalid = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if not item["raw"].startswith("CSI_DATA,"):
            continue
        try:
            row = next(csv.reader([item["raw"]], strict=True))
            if len(row) != 25:
                raise ValueError("unexpected CSI column count")
            samples = json.loads(row[-1])
            length = int(row[-3])
            flag = int(row[-2])
            channel = int(row[16])
            if not isinstance(samples, list) or len(samples) != length or length <= 4 or length % 2:
                raise ValueError("invalid CSI array length")
            if flag not in (0, 1) or not all(type(x) is int for x in samples):
                raise ValueError("invalid CSI array or flag")
        except (IndexError, ValueError, csv.Error):
            invalid += 1
            continue
        stamps.append(item["host_ns"])
        lengths[length] += 1
        flags[flag] += 1
        channels[channel] += 1
    if len(stamps) < 2:
        raise RuntimeError(f"Insufficient valid CSI rows ({len(stamps)} valid, {invalid} malformed)")
    intervals = [(b-a) / 1e6 for a, b in zip(stamps, stamps[1:])]
    span = (stamps[-1] - stamps[0]) / 1e9
    print(json.dumps(dict(valid=len(stamps), malformed=invalid, first_to_last_s=round(span, 4),
                          rate_hz=round((len(stamps)-1)/span, 2),
                          median_gap_ms=round(statistics.median(intervals), 3),
                          max_gap_ms=round(max(intervals), 3), lengths=lengths,
                          first_word_invalid=flags, channels=channels)))
