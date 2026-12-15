# CWT → HDF5 feature generation
# - LF: 80–450 Hz, HF: 450–1700 Hz (the original used 80–400 / 500–1700 Hz)
# - RMS pooling: 10 ms window, 10 ms hop
# - Event frames: 50% overlap; non-event: no overlap
# - Labeling: any-overlap rule (isevent=1 if overlap exists)
# - Output: all_2010_dp4(.h5), all_2010_dp4_event50(.h5)
# ==========================================================
import os, re, math, pathlib, warnings, json
import numpy as np
import pandas as pd
import soundfile as sf
import h5py
import pywt
from scipy.signal import resample_poly, butter, sosfiltfilt

# ---------------- USER CONFIG ----------------
HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))   # ML/
DATA_DIR   = os.environ.get("BS_DATA_DIR", os.path.join(PROJECT_ROOT, "datasets", "bowel-sounds", "data"))
FILES_CSV  = os.path.join(DATA_DIR, "files.csv")
OUT = os.environ.get("CELIK_OUT_DIR", HERE)
OUT_DIR    = os.path.join(OUT, "cwt10ms_new2010_dp4_FRchanged")

EVENT50    = True  # True: sadece event karelerinde %50 overlap
H5_NAME    = "all_2010_dp4_event50.h5" if EVENT50 else "all_2010_dp4.h5"
H5_PATH    = os.path.join(OUT_DIR, H5_NAME)

# audio & framing
TARGET_SR  = 44100
WIN_S      = 0.010
HOP_EVENT_FRAC = 0.5   # sadece isevent=1 için, EVENT50=True iken

# stable preproc
BPW_LOW, BPW_HIGH = 40.0, 2000.0
BPW_ORDER         = 6
PREEMPH_A         = 0.97
PEAK_NORM         = True
DITHER_EPS        = 1e-5

# dual-path CWT
LF_LOW, LF_HIGH   = 80.0, 450.0
HF_LOW, HF_HIGH   = 450.0, 1700.0
VOICES_PER_OCT    = 12
WAVELET_NAME      = "morl"

# CWT post
LOG_MAG           = True
SCALEWISE_ZSCORE  = False
EPS               = 1e-8

# HDF5 I/O
FLUSH_EVERY       = 8192
H5_CHUNK_FRAMES   = 4096
H5_COMPRESS       = "gzip"
H5_COMPRESS_LVL   = 2

# Labeling
NAN_IS_EVENT      = True

# ----------------------------------------------------------
def ensure_dir(p: str): pathlib.Path(p).mkdir(parents=True, exist_ok=True)
def _nn(a): return np.nan_to_num(a, nan=0.0, posinf=1e6, neginf=-1e6).astype(np.float32)

def gcd_resample(x, sr_from, sr_to):
    if sr_from == sr_to: return x.astype(np.float32), sr_from
    g = math.gcd(sr_from, sr_to)
    up, down = sr_to // g, sr_from // g
    return resample_poly(x, up, down).astype(np.float32), sr_to

def load_wav_mono(path: str, target_sr: int):
    x, sr = sf.read(path, dtype='float32', always_2d=False)
    if x.ndim == 2: x = x.mean(axis=1)
    x, sr = gcd_resample(x, sr, target_sr)
    return x, sr

def bandpass_sos(x, sr, low, high, order=6):
    nyq = sr * 0.5
    low  = max(1.0, min(low,  nyq - 100.0))
    high = max(low + 10.0, min(high, nyq - 1.0))
    sos = butter(order, [low/nyq, high/nyq], btype='band', output='sos')
    y = sosfiltfilt(sos, x.astype(np.float64)).astype(np.float32)
    return y

def preprocess_signal(x, sr):
    # DC
    x = x - np.mean(x); x = _nn(x)
    # STABLE bandpass
    x = bandpass_sos(x, sr, BPW_LOW, BPW_HIGH, BPW_ORDER); x = _nn(x)
    # pre-emphasis
    if len(x) > 1:
        x = np.append(x[0], x[1:] - PREEMPH_A * x[:-1]).astype(np.float32)
    x = _nn(x)
    # dither: tamamen sessizse az gürültü
    if np.max(np.abs(x)) < 1e-6:
        x = x + DITHER_EPS * np.random.randn(*x.shape).astype(np.float32)
    # peak norm
    if PEAK_NORM:
        peak = np.max(np.abs(x)) + 1e-8
        x = (x / peak).astype(np.float32)
    return _nn(x)

def make_scales(sr, fmin, fmax, voices_per_oct=12, wavelet='morl'):
    n_oct    = np.log2(fmax / fmin)
    n_scales = max(2, int(np.ceil(n_oct * voices_per_oct)))
    freqs    = np.logspace(np.log10(fmin), np.log10(fmax), num=n_scales)
    fc       = pywt.central_frequency(wavelet=wavelet)
    scales   = fc * sr / freqs
    return scales.astype(np.float32), freqs.astype(np.float32)

def cwt_full(x: np.ndarray, sr: int, scales: np.ndarray, wavelet: str):
    coeffs, _ = pywt.cwt(x, scales, wavelet, sampling_period=1.0/sr, method='fft')
    X = np.abs(coeffs).astype(np.float32)
    if LOG_MAG: X = np.log1p(X)
    if SCALEWISE_ZSCORE:
        mu = X.mean(axis=1, keepdims=True); sd = X.std(axis=1, keepdims=True)
        X  = (X - mu) / (sd + EPS)
    return _nn(X)

def cwt_frame_column_rms(X_full: np.ndarray, s_start: int, win: int):
    T = X_full.shape[1]
    s_end = min(s_start + win, T)
    seg = X_full[:, s_start:s_end]
    if seg.shape[1] <= 1:
        col = seg[:, :1]
    else:
        col = np.sqrt(np.mean(seg**2, axis=1, keepdims=True) + 1e-12)
    return col[:, 0].astype(np.float32)

def parse_suffix(fname: str):
    m = re.match(r'^(\d+)_([A-Za-z]+)\.wav$', fname)
    return m.group(2).lower() if m else ""

def read_intervals(csv_path: str):
    try: df = pd.read_csv(csv_path)
    except Exception: return []
    cols = {c.lower(): c for c in df.columns}
    for r in ["start","end","category"]:
        if r not in cols: return []
    starts = pd.to_numeric(df[cols["start"]], errors="coerce").values
    ends   = pd.to_numeric(df[cols["end"]],   errors="coerce").values
    cats   = df[cols["category"]].astype("object").values
    out=[]
    for s,e,c in zip(starts, ends, cats):
        if not np.isfinite(s) or not np.isfinite(e) or e<=s: continue
        cat = "nan" if (pd.isna(c) or str(c).strip()=="" or str(c).lower()=="nan") else str(c).strip().lower()
        out.append((float(s), float(e), cat))
    out.sort(key=lambda z:z[0])
    return out

def frame_label_any_overlap(t0, t1, intervals, nan_is_event=True):
    hits=[]
    for s,e,cat in intervals:
        if t1<=s or t0>=e: continue
        inter = min(t1,e) - max(t0,s)
        if inter>0: hits.append((inter, cat))
    if not hits: return 0, "nan"
    hits.sort(key=lambda z:z[0], reverse=True)
    for _,cat in hits:
        if str(cat).lower()!="nan": return 1, str(cat).lower()
    return (1 if nan_is_event else 0), "nan"

class H5Writer:
    def __init__(self, out_path, n_total, scales_lf, freqs_lf, scales_hf, freqs_hf, attrs: dict):
        ensure_dir(os.path.dirname(out_path))
        self.f = h5py.File(out_path, "w")
        self.X = self.f.create_dataset("X", shape=(0, n_total), maxshape=(None, n_total),
                                       chunks=(H5_CHUNK_FRAMES, n_total), dtype="float32",
                                       compression=H5_COMPRESS, compression_opts=H5_COMPRESS_LVL)
        str_dt = h5py.string_dtype(encoding='utf-8')
        self.filename  = self.f.create_dataset("filename",  shape=(0,), maxshape=(None,), dtype=str_dt)
        self.split     = self.f.create_dataset("split",     shape=(0,), maxshape=(None,), dtype=str_dt)
        self.suffix    = self.f.create_dataset("suffix",    shape=(0,), maxshape=(None,), dtype=str_dt)
        self.cls       = self.f.create_dataset("class",     shape=(0,), maxshape=(None,), dtype=str_dt)
        self.isevent   = self.f.create_dataset("isevent",   shape=(0,), maxshape=(None,), dtype="i1")
        self.t0        = self.f.create_dataset("t0",        shape=(0,), maxshape=(None,), dtype="f4")
        self.t1        = self.f.create_dataset("t1",        shape=(0,), maxshape=(None,), dtype="f4")
        self.sr        = self.f.create_dataset("sr",        shape=(0,), maxshape=(None,), dtype="i4")
        self.frame_idx = self.f.create_dataset("frame_idx", shape=(0,), maxshape=(None,), dtype="i4")
        self.f.create_dataset("scales_lf", data=np.asarray(scales_lf, dtype=np.float32))
        self.f.create_dataset("freqs_lf",  data=np.asarray(freqs_lf,  dtype=np.float32))
        self.f.create_dataset("scales_hf", data=np.asarray(scales_hf, dtype=np.float32))
        self.f.create_dataset("freqs_hf",  data=np.asarray(freqs_hf,  dtype=np.float32))
        for k,v in attrs.items():
            try: self.f.attrs[k]=v
            except TypeError: self.f.attrs[k]=str(v)
        self.N=0
    def append(self, Xi, meta: dict):
        B = Xi.shape[0]; n_new = self.N + B
        self.X.resize((n_new, self.X.shape[1]))
        for ds in [self.filename,self.split,self.suffix,self.cls,self.isevent,self.t0,self.t1,self.sr,self.frame_idx]:
            ds.resize((n_new,))
        s = slice(self.N, n_new)
        self.X[s,:]        = Xi
        self.filename[s]   = meta["filename"]
        self.split[s]      = meta["split"]
        self.suffix[s]     = meta["suffix"]
        self.cls[s]        = meta["class"]
        self.isevent[s]    = np.asarray(meta["isevent"], dtype=np.int8)
        self.t0[s]         = np.asarray(meta["t0"], dtype=np.float32)
        self.t1[s]         = np.asarray(meta["t1"], dtype=np.float32)
        self.sr[s]         = np.asarray(meta["sr"], dtype=np.int32)
        self.frame_idx[s]  = np.asarray(meta["frame_idx"], dtype=np.int32)
        self.N = n_new
    def close(self):
        self.f.flush(); self.f.close()

# ---------------- MAIN ----------------
if __name__ == "__main__":
    warnings.filterwarnings("ignore")

    # split map
    files_df = pd.read_csv(FILES_CSV)
    files_df.columns = [c.strip().lower() for c in files_df.columns]
    col_split = "train/test" if "train/test" in files_df.columns else "split"
    split_map = dict(zip(files_df["filename"].astype(str), files_df[col_split].astype(str)))

    # list wavs
    all_wavs = sorted([f for f in os.listdir(DATA_DIR) if f.lower().endswith(".wav")])
    ensure_dir(OUT_DIR)

    # scales
    scales_lf, freqs_lf = make_scales(TARGET_SR, LF_LOW, LF_HIGH, VOICES_PER_OCT, WAVELET_NAME)
    scales_hf, freqs_hf = make_scales(TARGET_SR, HF_LOW, HF_HIGH, VOICES_PER_OCT, WAVELET_NAME)
    n_lf, n_hf = int(scales_lf.shape[0]), int(scales_hf.shape[0])
    n_total    = n_lf + n_hf

    attrs = dict(
        run_tag="_dp4_final",
        target_sr=TARGET_SR,
        win_s=WIN_S,
        hop_event_frac=(HOP_EVENT_FRAC if EVENT50 else None),
        rule="any-overlap",
        bands_json=json.dumps(dict(lf=[float(LF_LOW), float(LF_HIGH)], hf=[float(HF_LOW), float(HF_HIGH)])),
        band_slices_json=json.dumps(dict(lf=[0, int(n_lf)], hf=[int(n_lf), int(n_total)])),
        preproc=f"dc→bandpass_sos({BPW_LOW}-{BPW_HIGH}Hz,o={BPW_ORDER})→preemph({PREEMPH_A})→dither({DITHER_EPS})→{'peaknorm' if PEAK_NORM else 'none'}",
        log_mag=LOG_MAG,
        scalewise_zscore=SCALEWISE_ZSCORE,
        pooling="rms",
        nan_is_event=NAN_IS_EVENT,
    )
    writer = H5Writer(H5_PATH, n_total, scales_lf, freqs_lf, scales_hf, freqs_hf, attrs)

    # framing constants
    win = int(round(WIN_S * TARGET_SR))
    hop_base  = win
    hop_event = max(1, int(round(win * HOP_EVENT_FRAC)))

    Xbuf = []
    meta = {k: [] for k in ["filename","split","suffix","class","isevent","t0","t1","sr","frame_idx"]}
    total = 0

    for wav_name in all_wavs:
        wav_path = os.path.join(DATA_DIR, wav_name)
        csv_path = os.path.join(DATA_DIR, os.path.splitext(wav_name)[0] + ".csv")
        intervals = read_intervals(csv_path) if os.path.exists(csv_path) else []

        x, sr = load_wav_mono(wav_path, TARGET_SR)
        if len(x) < win: continue

        # preprocess (stability log)
        x = preprocess_signal(x, sr)
        if not np.isfinite(x).all():
            print(f"[WARN] NaN/Inf after preprocess in {wav_name}, skipping."); continue
        if np.std(x) < 1e-8:
            # çok sessizse dither tekrar
            x = x + DITHER_EPS * np.random.randn(*x.shape).astype(np.float32)

        # CWT once per band
        X_lf_full = cwt_full(x, sr, scales_lf, WAVELET_NAME)
        X_hf_full = cwt_full(x, sr, scales_hf, WAVELET_NAME)

        # quick health check per file
        if (X_lf_full.std() < 1e-8) and (X_hf_full.std() < 1e-8):
            print(f"[WARN] CWT near-constant in {wav_name} (std≈0). Check file.")  # continue if you prefer
        filename = wav_name
        split    = split_map.get(wav_name, "train")
        suffix   = parse_suffix(wav_name)

        s = 0; fidx = 0
        while s + win <= len(x):
            t0_i = s / sr; t1_i = (s + win) / sr
            isev, cls = frame_label_any_overlap(t0_i, t1_i, intervals, nan_is_event=NAN_IS_EVENT)

            col_lf = cwt_frame_column_rms(X_lf_full, s, win)
            col_hf = cwt_frame_column_rms(X_hf_full, s, win)
            Xi     = np.concatenate([col_lf, col_hf], axis=0)

            Xbuf.append(Xi)
            meta["filename"].append(filename)
            meta["split"].append(split)
            meta["suffix"].append(suffix)
            meta["class"].append(cls)
            meta["isevent"].append(isev)
            meta["t0"].append(t0_i)
            meta["t1"].append(t1_i)
            meta["sr"].append(sr)
            meta["frame_idx"].append(fidx)

            fidx += 1
            if EVENT50 and isev == 1:
                s += hop_event
            else:
                s += hop_base

            if len(Xbuf) >= FLUSH_EVERY:
                writer.append(np.stack(Xbuf, axis=0), meta)
                total += len(Xbuf)
                Xbuf = []; meta = {k: [] for k in meta}

    if len(Xbuf) > 0:
        writer.append(np.stack(Xbuf, axis=0), meta)
        total += len(Xbuf)

    writer.close()
    print(f"\n✅ HDF5 hazır: {H5_PATH}")
    print(f"Toplam frame: {total}")

    # -------- quick verification on the produced H5 --------
    with h5py.File(H5_PATH, "r") as f:
        Xh = np.array(f["X"][:10000], dtype=np.float32)  # ilk 10k hızlı kontrol
        std_all = Xh.std(axis=0)
        zcount  = int((std_all < 1e-8).sum())
        print(f"[VERIFY] sample std min/max: {std_all.min():.3e}/{std_all.max():.3e} | zero-std feats in sample: {zcount}")
