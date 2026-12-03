import csv
import json
import sys
from pathlib import Path
from collections import Counter
import cv2

folder = Path(sys.argv[1])
with (folder / 'external.frames.csv').open() as f:
    stamps = []
    for i, row in enumerate(csv.DictReader(f)):
        stamp = int(row['host_ns'])
        assert int(row['frame_id']) == i and (not stamps or stamp > stamps[-1])
        stamps.append(stamp)
cap = cv2.VideoCapture(str(folder / 'external.avi'))
frames = 0
while cap.grab():
    frames += 1
cap.release()
assert frames == len(stamps)
start, end = stamps[0], stamps[-1]
valid = bad = 0
first = last = prev = None
max_gap = 0
lengths = Counter()
with (folder / 'csi.jsonl').open(encoding='utf-8') as f:
    for line in f:
        rec = json.loads(line)
        if not rec['raw'].startswith('CSI_DATA,'):
            continue
        at = rec['host_ns']
        try:
            cols = next(csv.reader([rec['raw']], strict=True))
            n = int(cols[-3])
            arr = json.loads(cols[-1])
            if len(cols) != 25 or len(arr) != n or not all(type(x) is int for x in arr):
                raise ValueError()
        except (ValueError, csv.Error, IndexError):
            bad += start <= at <= end
            continue
        if first is None:
            first = at
        last = at
        if start <= at <= end:
            lengths[n] += 1
            valid += 1
            if prev is not None:
                max_gap = max(max_gap, at-prev)
            prev = at
seconds = (end-start)/1e9
assert first <= start and end <= last and seconds >= (float(sys.argv[2]) if len(sys.argv) > 2 else 1200) and valid > 0
print(json.dumps(dict(video_frames=frames, common_seconds=round(seconds,3),
                      valid_csi=valid, malformed_csi=bad, lengths=lengths,
                      rate_hz=round(valid/seconds,2), max_gap_ms=round(max_gap/1e6,2))))
