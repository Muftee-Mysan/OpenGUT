"""Compare classify_bs.py's events CSV with the board code's (bs_pc).
Usage: python compare.py script_events.csv board_events.csv"""
import csv, sys
from collections import Counter
def load(p):
    with open(p) as f:
        return [dict(r, start=float(r["start_s"]), end=float(r["end_s"])) for r in csv.DictReader(f)]
def label(r):
    return r["type"] if not r["rejected"] else "rej:" + r["rejected"]
py, c = load(sys.argv[1]), load(sys.argv[2])
used, pairs = set(), []
for a in py:
    best, bo = None, 0.0
    for j, b in enumerate(c):
        if j in used: continue
        o = min(a["end"], b["end"]) - max(a["start"], b["start"]) + 0.02
        if o > bo: best, bo = j, o
    if best is not None:
        used.add(best); pairs.append((a, c[best]))
only_py = len(py) - len(pairs); only_c = len(c) - len(used)
agree = sum(label(a) == label(b) for a, b in pairs)
print(f"events: script {len(py)}, board {len(c)}; matched {len(pairs)}, script only {only_py}, board only {only_c}")
print(f"same type / rejection for matched events: {agree}/{len(pairs)} ({100*agree/max(1,len(pairs)):.1f} %)")
dt = sorted(abs(a['start'] - b['start']) for a, b in pairs)
if dt: print(f"start time difference: median {1000*dt[len(dt)//2]:.1f} ms, max {1000*dt[-1]:.1f} ms")
conf = Counter((label(a), label(b)) for a, b in pairs if label(a) != label(b))
if conf:
    print("differences (script -> board):")
    for (x, y), n in conf.most_common(): print(f"  {x:14s} -> {y:14s} {n}")
