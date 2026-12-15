"""Annotation website for bowel-sound events in DENOISED recordings
(e.g. the ANC output: left = raw ambient, right = denoised body).

The same tool as annotator/, for recordings that are already denoised:
  - no display denoising (the files are denoised already)
  - the raw recording's body microphone (--raw folder, same file names and
    time base) is shown as an extra lane under the denoised body, on the same
    scale, and can be played or shown as the spectrogram, so you can hear
    whether the denoising removed a real sound or added noise
  - the adaptive threshold is the default (no --reference): each recording's
    own background + --bg-margin dB (defaults: 30 s window, 20th percentile,
    28 dB; pass --bg-margin etc. to change them)
Events are detected on the denoised body. Labels and cache are kept apart
from annotator/ (annotator_denoised/annotations, annotator_denoised/cache).

Run (from the repository root, OpenGut-BS-Models):
    python annotator_denoised/server.py --data path/to/denoised --raw "path/to/Data collection" --model-thr -1
    python annotator_denoised/server.py --data path/to/denoised --raw path/to/raw --bg-margin 24 --port 8001
then open http://localhost:8001 (default port 8001, so it can run next to annotator/).

Unknown options are passed to classify_bs (e.g. --bg-margin 24 --click-db -1,
--model-thr -1 to switch the model gate off, --reference thigh.wav for a fixed threshold).
"""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = os.path.join(os.path.dirname(HERE), "Models")
# classify_bs.py (signal classifier); classify_bs puts the device folder (model_scores.py) on the path
CLASSIFIER = next(d for d in (os.path.join(MODELS, "BS-Signal-Classifier"), os.path.dirname(HERE))
                  if os.path.isfile(os.path.join(d, "classify_bs.py")))
# device model folder: model_scores.py, the model and, by default, the recordings (data/)
DEVICE = os.path.join(MODELS, "FISC-net-SP-device")
sys.path.insert(0, CLASSIFIER)
import classify_bs as cb  # noqa: E402
import model_scores as ms  # noqa: E402

STATIC = os.path.join(HERE, "static")
CACHE = os.path.join(HERE, "cache")
ANNOT = os.path.join(HERE, "annotations")
TRAIN = os.path.join(HERE, "training_labels")
SPLITS = os.path.join(HERE, "splits.json")         # recording -> "train" / "test" (shared by all annotators)
BS_TYPES = ("SB", "MB", "CRS", "HS", "CS")
CONTENT = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
           ".css": "text/css; charset=utf-8"}

CFG = {}                       # data dir, reference, classifier args
_locks, _locks_guard = {}, threading.Lock()
_ref_thr = {}
_scores, _scores_guard = {}, threading.Lock()

# adaptive threshold defaults here (classify_bs's own defaults are the old 5 s / 10 dB)
BG_DEFAULTS = {"bg_window": 30.0, "bg_pct": 20.0, "bg_margin": 28.0}


# ---------------------------------------------------------------- helpers
def recordings():
    return sorted(f for f in os.listdir(CFG["data"]) if f.lower().endswith(".wav")
                  and os.path.isfile(os.path.join(CFG["data"], f)))


def rec_path(name):
    if not name or name not in recordings():
        raise ValueError(f"unknown recording: {name!r}")
    return os.path.join(CFG["data"], name)


def raw_index(folders):
    """File name -> path of every WAV under the --raw folders (subfolders included;
    the first folder that has a name wins)."""
    index = {}
    for folder in folders:
        for root, _, files in os.walk(folder):
            for f in sorted(files):
                if f.lower().endswith(".wav"):
                    index.setdefault(f, os.path.join(root, f))
    return index


def raw_path(name):
    """The raw (not denoised) recording with the same name, or None."""
    return CFG.get("raw_index", {}).get(name)


def threshold_label(ref_thr):
    if ref_thr is not None:
        return "reference"
    a = CFG["args"]
    floor = f", min {a.bg_floor:g} dB" if a.bg_floor is not None else ""
    return f"adaptive +{a.bg_margin:g} dB ({a.bg_pct:g}th pct, {a.bg_window:g} s{floor})"


def safe_annotator(a):
    a = re.sub(r"[^A-Za-z0-9_.-]", "_", (a or "").strip())[:40]
    if not a:
        raise ValueError("annotator name required")
    return a


def clean(v):
    if isinstance(v, float):
        return round(v, 4) if np.isfinite(v) else None     # NaN / +-inf are not valid JSON
    return v


def finite(o):
    """Replace NaN / inf anywhere in o by None (browsers reject them in JSON)."""
    if isinstance(o, dict):
        return {k: finite(v) for k, v in o.items()}
    if isinstance(o, list):
        return [finite(v) for v in o]
    if isinstance(o, float) and not np.isfinite(o):
        return None
    return o


def event_id(start_s, end_s):
    return f"{round(start_s * 1000)}-{round(end_s * 1000)}"


def reference_threshold():
    ref = CFG["reference"]
    if not ref:
        return None
    if ref not in _ref_thr:
        _ref_thr[ref] = cb.reference_threshold(ref, CFG["args"])
    return _ref_thr[ref]


def run_args(gate=True):
    """Classifier options; gate=False: the model gate off (labelling mode)."""
    if gate:
        return CFG["args"]
    a = argparse.Namespace(**vars(CFG["args"]))
    a.model_thr = None
    return a


def cache_key(path, gate=True):
    st = os.stat(path)
    args = run_args(gate)
    params = {k: v for k, v in vars(args).items() if k not in ("recordings", "out", "bin", "max_listen")}
    ref = CFG["reference"]
    ref_sig = [ref, os.stat(ref).st_mtime, os.stat(ref).st_size] if ref else None
    code = os.stat(cb.__file__).st_mtime          # re-classify when classify_bs.py changes
    model = ms.signature() if args.model_thr is not None else None
    blob = json.dumps([st.st_size, st.st_mtime, params, ref_sig, code, model], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def cache_file(name, gate=True):
    return os.path.join(CACHE, os.path.splitext(name)[0] + (".events.json" if gate else ".nogate.events.json"))


def cached(name, gate=True):
    """Cached classification if it is still valid, else None."""
    try:
        with open(cache_file(name, gate)) as f:
            d = json.load(f)
        return d if d.get("key") == cache_key(rec_path(name), gate) else None
    except (OSError, ValueError):
        return None


def model_scores(name):
    """FISC-net frame scores (100 per s) of a recording, kept in memory;
    None if the model cannot run in this environment."""
    path = rec_path(name)
    key = (path, os.stat(path).st_mtime)
    with _scores_guard:
        if key in _scores:
            return _scores[key]
    try:
        t = time.time()
        sc = ms.frame_scores(path)
        print(f"model scores {name}: {time.time() - t:.1f} s", flush=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sc = None
    with _scores_guard:
        _scores[key] = sc
    return sc


def classify(name, gate=True):
    """Events of a recording (cached). gate=False: model gate off (labelling
    mode); the events are the same, only "model" rejections are not made."""
    path = rec_path(name)
    gate = gate and CFG["args"].model_thr is not None
    args = run_args(gate)
    with _locks_guard:
        lock = _locks.setdefault(name, threading.Lock())
    with lock:
        d = cached(name, gate)
        if d:
            d["raw"] = raw_path(name) is not None        # --raw may differ from when it was cached
            return d
        t = time.time()
        ref_thr = reference_threshold()
        body, ambient = cb.load(path)
        scores = model_scores(name)                  # also without the gate: model_peak per event
        if gate and scores is None:
            raise RuntimeError("the FISC-net model could not run (see the server log); "
                               "start the server with --model-thr -1 to classify without it")
        det = cb.detect(body, ambient, args, ref_thr, scores)
        events = []
        for r in det["rows"]:
            e = {k: clean(v) for k, v in r.items()}
            e["id"] = event_id(r["start_s"], r["end_s"])
            events.append(e)
        d = {"key": cache_key(path, gate), "recording": name, "gate": gate, "duration_s": len(body) / cb.SR,
             "stereo": ambient is not None, "threshold_db": ref_thr,
             "threshold": threshold_label(ref_thr), "raw": raw_path(name) is not None,
             "reference": os.path.basename(CFG["reference"]) if CFG["reference"] else None,
             "skip_s": CFG["args"].skip_start, "clicks": int(det["clicks"]), "events": events,
             "model_thr": args.model_thr,
             "seconds": round(time.time() - t, 1)}
        os.makedirs(CACHE, exist_ok=True)
        tmp = cache_file(name, gate) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, cache_file(name, gate))
        print(f"classified {name}{'' if gate else ' (model gate off)'}: {len(events)} events in {d['seconds']} s",
              flush=True)
        return d


def read_segment(path, t0, t1, pad_s):
    """(body, ambient or None) from t0 - pad to t1 + pad at 16 kHz,
    zero-padded where the window runs past the recording."""
    info = sf.info(path)
    sr = info.samplerate
    a, b = int(round((t0 - pad_s) * sr)), int(round((t1 + pad_s) * sr))
    lo, hi = max(a, 0), min(b, info.frames)
    y = sf.read(path, start=lo, frames=max(hi - lo, 0), dtype="float32", always_2d=True)[0] if hi > lo \
        else np.zeros((0, info.channels), np.float32)
    y = np.pad(y, ((lo - a, b - hi), (0, 0)))
    if sr != cb.SR:
        g = np.gcd(sr, cb.SR)
        y = resample_poly(y, cb.SR // g, sr // g, axis=0).astype(np.float32)
    return (y[:, 1], y[:, 0]) if y.shape[1] > 1 else (y[:, 0], None)


def read_display(name, t0, t1, pad_s):
    """(denoised body, ambient or None, raw body or None) from t0 - pad to t1 + pad."""
    body, amb = read_segment(rec_path(name), t0, t1, pad_s)
    rp = raw_path(name)
    raw = read_segment(rp, t0, t1, pad_s)[0].astype(np.float64) if rp else None
    return body.astype(np.float64), None if amb is None else amb.astype(np.float64), raw


def minmax(x, buckets):
    buckets = max(1, min(buckets, len(x)))
    idx = (np.arange(buckets) * len(x)) // buckets
    return (np.round(np.minimum.reduceat(x, idx), 6).tolist(), np.round(np.maximum.reduceat(x, idx), 6).tolist())


def spectrogram(xp, pad, length, cols, fmax, nfft=1024):
    """dB spectrogram of xp[pad:pad+length], columns centred on an even grid."""
    cols = max(1, min(cols, length // 8))
    hop = length / cols
    centres = pad + (np.arange(cols) * hop + hop / 2).astype(int)
    frames = np.lib.stride_tricks.sliding_window_view(xp, nfft)[np.clip(centres - nfft // 2, 0, len(xp) - nfft)]
    frames = (frames - frames.mean(axis=1, keepdims=True)) * np.hanning(nfft)
    p = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    rows = int(fmax / (cb.SR / nfft)) + 1
    db = 10 * np.log10(p[:, :rows].T + 1e-14)          # (freq, time)
    hi = float(db.max())
    lo = float(np.percentile(db, 5))
    q = np.clip((db - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    return {"b64": base64.b64encode(q[::-1].tobytes()).decode(), "rows": rows, "cols": cols,
            "fmax": (rows - 1) * cb.SR / nfft, "db_lo": lo, "db_hi": hi}


def window(q):
    name = q["name"]
    path = rec_path(name)
    t0, dur = float(q.get("start", 0)), min(float(q.get("dur", 10)), 120)
    width = int(q.get("width", 1500))
    fmax = min(float(q.get("fmax", 1500)), cb.SR / 2)
    pad = 0.5
    body, amb, raw = read_display(name, t0, t0 + dur, pad)
    p, n = int(pad * cb.SR), int(round(dur * cb.SR))
    lo, hi = float(q.get("lo", 80)), float(q.get("hi", 2000))
    out = {"name": name, "start": t0, "dur": dur, "band": [lo, hi]}
    for key, sig in (("body", body), ("raw", raw), ("ambient", amb)):
        if sig is None:
            out[key] = None
            continue
        f = cb.bandpass(sig, (lo, hi))[p:p + n]
        mn, mx = minmax(f, width)
        out[key] = {"min": mn, "max": mx, "peak": float(np.abs(f).max()) if len(f) else 0.0,
                    "rms": float(np.sqrt(np.mean(f ** 2))) if len(f) else 0.0}
    want = q.get("specch", "body")
    spec_sig, channel = {"ambient": (amb, "ambient"), "raw": (raw, "raw")}.get(want, (body, "body"))
    if spec_sig is None:
        spec_sig, channel = body, "body"
    out["spec"] = spectrogram(spec_sig, p, n, width, fmax)
    out["spec"]["channel"] = channel
    out["model"] = None
    if q.get("model", "1") == "1":
        sc = model_scores(name)
        if sc is not None:
            a = max(0, int(np.floor(t0 * ms.FPS)))
            b = min(len(sc), int(np.ceil((t0 + dur) * ms.FPS)) + 1)
            seg = sc[a:b] if b > a else np.zeros(0, np.float32)
            out["model"] = {"t0": a / ms.FPS, "fps": ms.FPS, "thr": CFG["args"].model_thr,
                            "s": [None if v != v else round(float(v), 3) for v in seg]}
    return out


def audio(q):
    t0, dur = float(q.get("start", 0)), min(float(q.get("dur", 10)), 120)
    ch = q.get("ch", "body")
    body, amb, raw = read_display(q["name"], t0, t0 + dur, 0.5)
    p, n = int(0.5 * cb.SR), int(round(dur * cb.SR))

    def prep(s):
        if q.get("filter", "1") == "1":
            s = cb.bandpass(s, (80, 2000))
        return s[p:p + n]

    if ch == "ambient" and amb is not None:
        y = prep(amb)
    elif ch == "both" and amb is not None:
        y = np.stack([prep(amb), prep(body)], axis=1)       # left ambient, right denoised body
    elif ch == "raw" and raw is not None:
        y = prep(raw)
    elif ch == "compare" and raw is not None:
        y = np.stack([prep(raw), prep(body)], axis=1)       # left raw body, right denoised body (one gain)
    else:
        y = prep(body)
    if q.get("normalize", "1") == "1":
        y = y / max(np.abs(y).max(), 1e-9) * 0.9
    buf = io.BytesIO()
    sf.write(buf, np.clip(y, -1, 1), cb.SR, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def ann_file(annotator, name):
    return os.path.join(ANNOT, safe_annotator(annotator), os.path.splitext(name)[0] + ".json")


def load_annotations(annotator, name):
    rec_path(name)
    try:
        with open(ann_file(annotator, name)) as f:
            return json.load(f)
    except OSError:
        return {"recording": name, "annotator": safe_annotator(annotator), "events": {}, "added": []}


def merge_spans(spans):
    """Sorted, merged [start, end] spans (seconds) of complete windows."""
    out = []
    for a, b in sorted((float(a), float(b)) for a, b in spans if float(b) > float(a)):
        if out and a <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [[round(a, 3), round(b, 3)] for a, b in out]


def load_splits():
    try:
        with open(SPLITS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def set_split(name, split):
    rec_path(name)
    if split not in ("", "train", "test"):
        raise ValueError(f"split must be train, test or empty, not {split!r}")
    d = load_splits()
    if split:
        d[name] = split
    else:
        d.pop(name, None)
    tmp = SPLITS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, sort_keys=True)
    os.replace(tmp, SPLITS)
    return {"ok": True, "splits": d}


def save_annotations(annotator, name, doc):
    rec_path(name)
    doc = {"recording": name, "annotator": safe_annotator(annotator), "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
           "events": doc.get("events", {}), "added": doc.get("added", []), "notes": doc.get("notes", ""),
           "complete": merge_spans(doc.get("complete", []))}
    path = ann_file(annotator, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=1)
    os.replace(tmp, path)
    return {"ok": True, "saved": doc["saved"]}


def recording_list(annotator):
    out = []
    splits = load_splits()
    for name in recordings():
        path = os.path.join(CFG["data"], name)
        item = {"name": name, "size_mb": round(os.path.getsize(path) / 1e6, 1), "split": splits.get(name, "")}
        try:
            info = sf.info(path)
            item["duration_s"] = info.frames / info.samplerate
            item["channels"] = info.channels
        except Exception as e:  # noqa: BLE001
            item["error"] = str(e)
        d = None
        for gate in (True, False):
            try:
                with open(cache_file(name, gate)) as f:
                    d = json.load(f)
                break
            except (OSError, ValueError):
                pass
        if d:
            item["n_events"] = sum(not e["rejected"] for e in d["events"])
            item["classified"] = True
        if annotator:
            try:
                a = load_annotations(annotator, name)
                item["n_reviewed"] = len(a.get("events", {}))
                item["n_added"] = len(a.get("added", []))
                item["complete_s"] = round(sum(b - a_ for a_, b in a.get("complete", [])), 1)
            except ValueError:
                pass
        out.append(item)
    return out


def export_csv(annotator):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["annotator", "recording", "source", "event_id", "start_s", "end_s", "auto_type", "auto_rejected",
                "model_peak", "verdict", "true_type", "note"])
    folder = os.path.join(ANNOT, safe_annotator(annotator))
    for fn in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not fn.endswith(".json"):
            continue
        with open(os.path.join(folder, fn)) as f:
            d = json.load(f)
        peaks = {}
        for gate in (False, True):               # model score from the current classification
            try:
                with open(cache_file(d["recording"], gate)) as f:
                    peaks.update({e["id"]: e.get("model_peak") for e in json.load(f)["events"]})
            except (OSError, ValueError, KeyError):
                pass
        for eid, v in sorted(d.get("events", {}).items(), key=lambda kv: kv[1].get("start_s", 0)):
            w.writerow([annotator, d["recording"], "auto", eid, v.get("start_s"), v.get("end_s"), v.get("auto_type"),
                        v.get("rejected"), peaks.get(eid, v.get("model_peak")), v.get("verdict"), v.get("true_type"),
                        v.get("note", "")])
        for v in d.get("added", []):
            w.writerow([annotator, d["recording"], "added", "", v.get("start_s"), v.get("end_s"), "", "", "",
                        "missed", v.get("true_type"), v.get("note", "")])
    return buf.getvalue()


def is_bs(v):
    """Training label of a reviewed event: True (BS), False (not BS) or None
    (not decided). A true type decides; else C confirms the classifier
    (kept = BS, rejected = not BS) and W says the opposite."""
    t = v.get("true_type")
    if t:
        return t != "not BS"
    if v.get("verdict") == "correct":
        return not v.get("rejected")
    if v.get("verdict") == "wrong":
        return bool(v.get("rejected"))
    return None


def overlaps(a0, a1, spans):
    return any(a0 < b and a1 > a for a, b in spans)


def export_training(annotator):
    """Writes the complete windows of every recording as training labels into
    training_labels/<annotator>/ (see README.txt there); returns a summary."""
    annotator = safe_annotator(annotator)
    src = os.path.join(ANNOT, annotator)
    out = os.path.join(TRAIN, annotator)
    os.makedirs(out, exist_ok=True)
    for fn in os.listdir(out):                       # rewritten from scratch every time
        if fn.endswith((".txt", ".npy", ".csv")):
            os.remove(os.path.join(out, fn))
    splits = load_splits()
    rows, warnings = [], []
    for fn in sorted(os.listdir(src)) if os.path.isdir(src) else []:
        if not fn.endswith(".json"):
            continue
        with open(os.path.join(src, fn)) as f:
            d = json.load(f)
        spans = merge_spans(d.get("complete", []))
        if not spans:
            continue
        name = d["recording"]
        stem = os.path.splitext(name)[0]
        bs, undecided = [], 0
        for v in d.get("events", {}).values():
            if not overlaps(v["start_s"], v["end_s"], spans):
                continue
            lab = is_bs(v)
            if lab is None:
                undecided += 1
            elif lab:
                bs.append((v["start_s"], v["end_s"], v.get("true_type") or v.get("auto_type") or "BS"))
        for a in d.get("added", []):
            if overlaps(a["start_s"], a["end_s"], spans) and a.get("true_type") != "not BS":
                bs.append((a["start_s"], a["end_s"], a.get("true_type") or "BS"))
        bs.sort()
        # kept events of the current classification in complete windows that were never reviewed
        # (e.g. after changing --margin the events and their ids change)
        cur = None
        for gate in (False, True):
            try:
                with open(cache_file(name, gate)) as f:
                    cur = json.load(f)
                break
            except (OSError, ValueError):
                pass
        unreviewed = 0
        if cur:
            unreviewed = sum(1 for e in cur["events"] if (not e["rejected"] or e["rejected"] == "model")
                             and e["id"] not in d.get("events", {}) and overlaps(e["start_s"], e["end_s"], spans))
        if undecided or unreviewed:
            warnings.append(f"{name}: {unreviewed} unreviewed and {undecided} undecided event(s) in complete windows")
        with open(os.path.join(out, f"{stem}.txt"), "w") as f:              # data-2 / Audacity label format
            for a, b, t in bs:
                f.write(f"{a:.3f}\t{b:.3f}\t{t}\n")
        with open(os.path.join(out, f"{stem}.windows.txt"), "w") as f:
            for a, b in spans:
                f.write(f"{a:.3f}\t{b:.3f}\n")
        info = sf.info(rec_path(name))
        frames = np.full(int(np.ceil(info.frames / info.samplerate * ms.FPS)), -1, np.int8)   # -1 unlabelled
        for a, b in spans:
            frames[int(round(a * ms.FPS)):int(round(b * ms.FPS))] = 0
        for a, b, _ in bs:
            seg = slice(int(np.floor(a * ms.FPS)), int(np.ceil(b * ms.FPS)))
            frames[seg] = np.where(frames[seg] >= 0, 1, frames[seg])
        np.save(os.path.join(out, f"{stem}.frames.npy"), frames)
        labelled = sum(b - a for a, b in spans)
        rows.append({"recording": name, "path": rec_path(name), "split": splits.get(name, ""),
                     "labelled_s": round(labelled, 1), "n_bs": len(bs),
                     "bs_s": round(float((frames == 1).sum()) / ms.FPS, 2), "unreviewed": unreviewed,
                     "undecided": undecided})
    with open(os.path.join(out, "manifest.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["recording", "path", "split", "labelled_s", "n_bs", "bs_s", "unreviewed",
                                          "undecided"])
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(out, "README.txt"), "w") as f:
        f.write(TRAIN_README)
    tot = {k: round(sum(r["labelled_s"] for r in rows if r["split"] == k), 1) for k in ("train", "test", "")}
    return {"folder": out, "recordings": len(rows), "labelled_s": tot, "n_bs": sum(r["n_bs"] for r in rows),
            "warnings": warnings}


TRAIN_README = """Training labels exported by the annotator (only windows marked complete).

Per recording <name>:
  <name>.txt          bowel sounds: start_s <tab> end_s <tab> type (data-2 / Audacity label format);
                      only sounds in complete windows
  <name>.windows.txt  the complete (labelled) spans: start_s <tab> end_s. Outside them nothing is known.
  <name>.frames.npy   int8, one value per 10 ms frame (the model's frame rate):
                      1 bowel sound, 0 no bowel sound, -1 not labelled (do not train on these frames)
manifest.csv          recording, audio path, split (train / test / empty = not assigned), labelled seconds,
                      bowel sounds, seconds of bowel sound, unreviewed / undecided events left in complete windows

A reviewed event is a bowel sound when its true type is SB/MB/CRS/HS/CS; without a true type, C on a kept
event (or W on a rejected one) means bowel sound, C on a rejected event (or W on a kept one) means not.
Added (missed) sounds are bowel sounds. Unreviewed events rejected as clipped / ambient / click / too long count as
not a bowel sound.
"""


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        if "/api/window" not in (a[0] if a else ""):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % a))

    def send(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(finite(body), allow_nan=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def handle_api(self, method):
        u = urlparse(self.path)
        q = {k: v[-1] for k, v in parse_qs(u.query).items()}
        body = {}
        if method == "POST":
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
        try:
            r = u.path
            if r == "/api/config":
                return self.send(200, {"data": CFG["data"], "raw": CFG["raw"], "reference": CFG["reference"],
                                       "types": cb.TYPES, "args": {k: v for k, v in vars(CFG["args"]).items()
                                                                   if k not in ("recordings", "out")}})
            if r == "/api/recordings":
                return self.send(200, recording_list(q.get("annotator")))
            if r == "/api/load":
                gate = str(body.get("gate", q.get("gate", "1"))) not in ("0", "false", "False")
                return self.send(200, classify(body.get("name") or q.get("name"), gate))
            if r == "/api/split" and method == "POST":
                return self.send(200, set_split(body.get("name"), body.get("split", "")))
            if r == "/api/export_training":
                return self.send(200, export_training(q.get("annotator") or body.get("annotator")))
            if r == "/api/window":
                return self.send(200, window(q))
            if r == "/api/audio":
                return self.send(200, audio(q), "audio/wav")
            if r == "/api/annotations" and method == "GET":
                return self.send(200, load_annotations(q.get("annotator"), q.get("name")))
            if r == "/api/annotations" and method == "POST":
                return self.send(200, save_annotations(body.get("annotator"), body.get("name"), body.get("doc", {})))
            if r == "/api/export":
                a = safe_annotator(q.get("annotator"))
                return self.send(200, export_csv(a), "text/csv",
                                 {"Content-Disposition": f'attachment; filename="annotations_{a}.csv"'})
            return self.send(404, {"error": "not found"})
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            return self.handle_api("GET")
        fn = "index.html" if path in ("/", "") else os.path.basename(path)
        full = os.path.join(STATIC, fn)
        if not os.path.isfile(full):
            return self.send(404, "not found", "text/plain")
        with open(full, "rb") as f:
            self.send(200, f.read(), CONTENT.get(os.path.splitext(fn)[1], "application/octet-stream"))

    def do_POST(self):
        return self.handle_api("POST")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--data", required=True, help="Folder with the denoised WAV recordings")
    ap.add_argument("--raw", action="append", default=[],
                    help="Folder with the raw recordings (same file names, subfolders searched) for the raw "
                         "body lane; repeat for several folders; optional")
    ap.add_argument("--reference", default="none",
                    help="Recording for a fixed threshold (e.g. the denoised thigh.wav); default 'none': adaptive "
                         "threshold, set with --bg-window / --bg-pct / --bg-margin / --bg-floor")
    own, rest = ap.parse_known_args()
    parser = cb.make_parser()
    parser.set_defaults(**BG_DEFAULTS)
    args = parser.parse_args(["_"] + rest)
    if args.click_db is not None and args.click_db < 0:
        args.click_db = None
    if args.model_thr is not None and args.model_thr < 0:
        args.model_thr = None
    ref = None if own.reference.lower() == "none" else own.reference
    if ref and not os.path.isfile(ref):
        print(f"reference {ref} not found: using the adaptive threshold")
        ref = None
    raw = [os.path.abspath(r) for r in own.raw]
    for r in raw:
        if not os.path.isdir(r):
            sys.exit(f"--raw folder not found: {r}")
    data = os.path.abspath(own.data)
    index = {k: v for k, v in raw_index(raw).items() if os.path.dirname(v) != data}   # never the denoised file itself
    CFG.update(data=data, raw=raw, raw_index=index, reference=os.path.abspath(ref) if ref else None, args=args)
    if ref:
        print(f"threshold {reference_threshold():.1f} dB from {ref}")
    else:
        print(f"threshold: {threshold_label(None)}")
    if raw:
        have = sum(raw_path(f) is not None for f in recordings())
        print(f"raw recordings from {'; '.join(raw)}: {have} of {len(recordings())} have a raw version")
    else:
        print("no --raw folder: the raw body lane is off")
    print(f"model gate: {'off' if args.model_thr is None else f'FISC-net score >= {args.model_thr:g}'}")
    srv = ThreadingHTTPServer((own.host, own.port), Handler)
    print(f"annotator on http://{'localhost' if own.host in ('127.0.0.1', '0.0.0.0') else own.host}:{own.port}"
          f"  (data: {CFG['data']}; Ctrl+C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
