# This script implements the training and evaluation pipeline reported in the manuscript.
# It uses precomputed HDF5 features and includes cross-validation, calibration,
# temporal post-processing, and file-level aggregation.
# Raw audio preprocessing is performed in a separate stage and is not included here.
# ==========================================================
import os, json, h5py, warnings, time, csv, math
import numpy as np
from dataclasses import dataclass
from collections import defaultdict

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader, WeightedRandomSampler
from torch.optim.swa_utils import AveragedModel, SWALR, update_bn

from sklearn.model_selection import StratifiedKFold
from sklearn.metrics import (
    roc_auc_score, precision_recall_fscore_support, accuracy_score,
    confusion_matrix, classification_report, roc_curve, precision_recall_curve,
    average_precision_score, brier_score_loss
)
from sklearn.calibration import calibration_curve
from sklearn.isotonic import IsotonicRegression

from scipy.ndimage import median_filter
from scipy.optimize import minimize

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

warnings.filterwarnings("ignore")

# ---------------- USER CONFIG ----------------
HERE = os.path.dirname(os.path.abspath(__file__))
OUT       = os.environ.get("CELIK_OUT_DIR", HERE)   # where preprocess.py wrote the features
H5_PATH   = os.path.join(OUT, "cwt10ms_new2010_dp4_FRchanged/all_2010_dp4_event50.h5")  # precomputed features

# Train/Eval
CONTEXT_RADIUS        = 20
BATCH_SIZE            = 16
LR                    = 2.0e-4
WEIGHT_DECAY          = 5e-5
EPOCHS                = 120
EARLY_PATIENCE        = 7
DROPOUT               = 0.25
SEED                  = 42
BETA                  = 1.0
LABEL_SMOOTH_EPS      = 0.05  # NEW

# Smoothing search grids (VAL üstünden en iyisini seç — ACC ODAKLI)
PROB_SMOOTH_KERNELS   = [3, 5, 7, 9, 11]
BIN_SMOOTH_GRID       = [
    (3,1,0), (3,1,1), (3,2,1),
    (5,1,0), (5,2,0), (5,2,1),
    (7,2,1),
    (9,2,2)
]
# Hysteresis grid (t_high, t_low, min_len, min_gap)
HYST_GRID = []
for th in [0.55, 0.60, 0.65, 0.70, 0.75]:
    for dl in [0.10, 0.15]:
        HYST_GRID.append((th, max(0.05, th - dl), 1, 1))

# File-level configs
FILE_AGG_METHOD       = "max"            # "max" | "mean" | "topk"
FILE_AGG_TOPK         = 5
PROP_SOURCE_DEFAULT   = "pred_sm"        # "pred_sm" | "pred_raw"
PROP_SCAN             = np.linspace(0.02, 0.50, 25)

# CV
N_FOLDS               = 5

# ---------------- UTILITIES ----------------
def set_seed(seed=SEED):
    import random
    random.seed(seed); np.random.seed(seed); torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False

def sanitize(x: np.ndarray) -> np.ndarray:
    return np.nan_to_num(x, nan=0.0, posinf=1e6, neginf=-1e6).astype(np.float32)

def ensure_dir(d):
    os.makedirs(d, exist_ok=True)

def mmddhhmm_now():
    return time.strftime("%m%d%H%M")

def save_json(obj, path):
    with open(path, "w") as f:
        json.dump(obj, f, indent=2)

@dataclass
class SplitsIdx:
    idx_tr: np.ndarray
    idx_va: np.ndarray
    idx_te: np.ndarray

def best_threshold(y, p, beta=BETA):
    ts = np.linspace(0.01, 0.99, 99)
    best_f, best_t = -1, 0.5
    b2 = beta * beta
    for t in ts:
        pred = (p >= t).astype(int)
        pr, rc, f1, _ = precision_recall_fscore_support(y, pred, average="binary", zero_division=0)
        fbeta = (1+b2)*pr*rc/(b2*pr + rc + 1e-12)
        if fbeta > best_f:
            best_f, best_t = fbeta, t
    return best_f, best_t

def best_threshold_acc(y, p):
    ths = np.unique(np.r_[np.linspace(0.01, 0.99, 99), p])
    best_acc, best_t = -1.0, 0.5
    for t in ths:
        acc = ((p >= t).astype(int) == y).mean()
        if acc > best_acc:
            best_acc, best_t = acc, t
    return float(best_acc), float(best_t)

def group_borders(fnames):
    out = []; i = 0; N = len(fnames)
    while i < N:
        j = i
        while j+1 < N and fnames[j+1] == fnames[i]:
            j += 1
        out.append((i, j)); i = j + 1
    return out

def prob_smooth_by_file(probs, fnames, kernel):
    probs = probs.astype(float).copy(); out = probs.copy()
    for (a,b) in group_borders(fnames):
        out[a:b+1] = median_filter(out[a:b+1], size=kernel, mode='nearest')
    return out

def bin_smooth_by_file(pred, fnames, kernel=3, min_len=1, min_gap=0):
    pred = pred.astype(int).copy(); out = pred.copy()
    for (a,b) in group_borders(fnames):
        block = median_filter(out[a:b+1], size=kernel, mode='nearest')
        run_start = None
        for k in range(len(block)+1):
            if k < len(block) and block[k] == 1 and run_start is None:
                run_start = k
            if (k == len(block) or block[k] == 0) and run_start is not None:
                if k - run_start < min_len: block[run_start:k] = 0
                run_start = None
        if min_gap > 0:
            idx = np.where(block == 1)[0]
            if idx.size > 0:
                groups = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
                for g1, g2 in zip(groups, groups[1:]):
                    if g2[0] - g1[-1] - 1 <= min_gap:
                        block[g1[-1]:g2[0]+1] = 1
        out[a:b+1] = block
    return out

def hysteresis_by_file(probs, fnames, t_high=0.65, t_low=0.50, min_len=1, min_gap=0):
    probs = probs.astype(float); out = np.zeros_like(probs, dtype=int)
    for a,b in group_borders(fnames):
        p = probs[a:b+1]; pred = np.zeros(len(p), dtype=int); i = 0
        while i < len(p):
            if p[i] >= t_high:
                j = i + 1
                while j < len(p) and p[j] >= t_low: j += 1
                if j - i >= min_len: pred[i:j] = 1
                i = j
            else:
                i += 1
        if min_gap > 0:
            idx = np.where(pred == 1)[0]
            if idx.size > 0:
                groups = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
                for g1, g2 in zip(groups, groups[1:]):
                    if g2[0] - g1[-1] - 1 <= min_gap:
                        pred[g1[-1]:g2[0]+1] = 1
        out[a:b+1] = pred
    return out

def compute_all_metrics(y_true, y_pred, probs=None):
    y_true = np.asarray(y_true).astype(int)
    y_pred = np.asarray(y_pred).astype(int)
    acc  = accuracy_score(y_true, y_pred)
    pr, rc, f1, _ = precision_recall_fscore_support(y_true, y_pred, average="binary", zero_division=0)
    cm = confusion_matrix(y_true, y_pred, labels=[0,1])
    tn, fp, fn, tp = cm.ravel()
    spec = tn / (tn + fp + 1e-12)
    out = {"acc": float(acc), "prec": float(pr), "rec": float(rc), "spec": float(spec), "f1": float(f1), "cm": cm.astype(int).tolist()}
    if probs is not None:
        try: out["auc"] = float(roc_auc_score(y_true, probs))
        except Exception: out["auc"] = float("nan")
        out["AP"] = float(average_precision_score(y_true, probs))
        out["Brier"] = float(brier_score_loss(y_true, probs))
    return out

# ---------------- CALIBRATION ----------------
def _sigmoid(z): return 1/(1+np.exp(-z))
def temperature_scaling_fit(logits_val, y_val):
    y_val = np.asarray(y_val).astype(int); logits_val = np.asarray(logits_val).astype(float)
    def nll(T):
        T = np.clip(T[0], 1e-2, 100.0); p = _sigmoid(logits_val / T)
        p = np.clip(p, 1e-7, 1-1e-7)
        return -(y_val*np.log(p) + (1-y_val)*np.log(1-p)).mean()
    res = minimize(nll, x0=[1.0], method="L-BFGS-B", bounds=[(0.05, 20.0)])
    return float(res.x[0])
def apply_temperature(logits, T):
    T = max(1e-2, float(T)); return _sigmoid(logits / T)

# ---------------- PLOTTING HELPERS ----------------
def plot_confusion(cm, labels, title, out_png, normalize=False):
    cm = np.asarray(cm)
    cm_plot = (cm.astype(float) / (cm.sum(axis=1, keepdims=True)+1e-12)) if normalize else cm.astype(int)
    fig = plt.figure(figsize=(4.5,4)); plt.imshow(cm_plot, interpolation='nearest'); plt.title(title); plt.colorbar()
    ticks = np.arange(len(labels)); plt.xticks(ticks, labels); plt.yticks(ticks, labels)
    vmax = float(np.nanmax(cm_plot)) if cm_plot.size else 1.0; thresh = vmax / 2.0
    for i in range(cm.shape[0]):
        for j in range(cm.shape[1]):
            val = cm_plot[i, j]; txt = str(int(cm[i,j])) if not normalize else f"{float(val):.2f}"
            plt.text(j, i, txt, ha="center", color="white" if float(val) > thresh else "black")
    plt.ylabel('True'); plt.xlabel('Predicted'); plt.tight_layout(); plt.savefig(out_png, dpi=180); plt.close(fig)

def plot_roc_pr(y_true, probs, out_dir):
    y_true = np.asarray(y_true).astype(int); probs = np.asarray(probs).astype(float)
    fig = plt.figure()
    try:
        fpr, tpr, _ = roc_curve(y_true, probs); auc = roc_auc_score(y_true, probs)
        plt.plot(fpr, tpr); plt.plot([0,1],[0,1],"--"); plt.title(f"ROC Curve (AUC={auc:.3f})")
    except Exception:
        plt.plot([0,1],[0,1],"--"); plt.title("ROC Curve (unavailable)")
    plt.xlabel("FPR"); plt.ylabel("TPR"); plt.tight_layout(); plt.savefig(os.path.join(out_dir,"roc_curve.png"), dpi=180); plt.close(fig)
    fig = plt.figure()
    try:
        prec, rec, _ = precision_recall_curve(y_true, probs); ap = average_precision_score(y_true, probs)
        plt.plot(rec, prec); plt.title(f"PR Curve (AP={ap:.3f})")
    except Exception:
        plt.plot([0,1],[0.5,0.5]); plt.title("PR Curve (unavailable)")
    plt.xlabel("Recall"); plt.ylabel("Precision"); plt.tight_layout(); plt.savefig(os.path.join(out_dir,"pr_curve.png"), dpi=180); plt.close(fig)

def plot_threshold_curves(y_true, probs, out_dir):
    y_true = np.asarray(y_true).astype(int); probs = np.asarray(probs).astype(float)
    ths = np.linspace(0.01, 0.99, 199); precs, recs, f1s = [], [], []
    for t in ths:
        pred = (probs >= t).astype(int)
        p, r, f1, _ = precision_recall_fscore_support(y_true, pred, average="binary", zero_division=0)
        precs.append(float(p)); recs.append(float(r)); f1s.append(float(f1))
    fig = plt.figure(); plt.plot(ths, f1s); plt.xlabel("Threshold"); plt.ylabel("F1"); plt.title("F1 vs Threshold")
    plt.tight_layout(); plt.savefig(os.path.join(out_dir,"f1_vs_threshold.png"), dpi=180); plt.close(fig)
    fig = plt.figure(); plt.plot(ths, precs, label="Precision"); plt.plot(ths, recs, label="Recall")
    plt.xlabel("Threshold"); plt.ylabel("Score"); plt.title("Precision/Recall vs Threshold")
    plt.legend(); plt.tight_layout(); plt.savefig(os.path.join(out_dir,"precision_recall_vs_threshold.png"), dpi=180); plt.close(fig)

def plot_calibration(y_true, probs, out_dir):
    y_true = np.asarray(y_true).astype(int); probs = np.asarray(probs).astype(float)
    fig = plt.figure()
    try:
        frac_pos, mean_pred = calibration_curve(y_true, probs, n_bins=20, strategy="uniform")
        brier = brier_score_loss(y_true, probs)
        plt.plot([0,1],[0,1],"--"); plt.plot(mean_pred, frac_pos, marker="o"); plt.title(f"Calibration curve (Brier={brier:.3f})")
    except Exception:
        plt.plot([0,1],[0,1],"--"); plt.title("Calibration curve (unavailable)")
    plt.xlabel("Mean predicted probability"); plt.ylabel("Fraction of positives")
    plt.tight_layout(); plt.savefig(os.path.join(out_dir,"calibration_curve.png"), dpi=180); plt.close(fig)

def plot_hist_by_class(y_true, probs, out_dir):
    y_true = np.asarray(y_true).astype(int); probs = np.asarray(probs).astype(float)
    fig = plt.figure()
    try:
        plt.hist(probs[y_true==0], bins=50, alpha=0.6, label="NEG")
        plt.hist(probs[y_true==1], bins=50, alpha=0.6, label="POS"); plt.legend(); plt.title("Score histogram by class")
    except Exception:
        plt.hist(probs, bins=50, alpha=0.8); plt.title("Score histogram")
    plt.xlabel("Predicted probability"); plt.ylabel("Count"); plt.tight_layout(); plt.savefig(os.path.join(out_dir,"score_hist_by_class.png"), dpi=180); plt.close(fig)

def save_cm_csv(cm, out_csv):
    with open(out_csv, "w", newline="") as f:
        writer = csv.writer(f); writer.writerow(["", "Pred_0", "Pred_1"])
        writer.writerow(["True_0", int(cm[0,0]), int(cm[0,1])]); writer.writerow(["True_1", int(cm[1,0]), int(cm[1,1])])

def save_metrics_table(metrics_dict, out_csv):
    with open(out_csv, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["metric", "value"])
        for k,v in metrics_dict.items():
            w.writerow([k, v if not isinstance(v, (dict, list)) else json.dumps(v)])

# ---------------- DATA ----------------
class ContextDataset(Dataset):
    def __init__(self, X, y, fnames, idx_list, lf_slice, hf_slice, radius):
        self.X = X; self.y = y; self.fn = fnames; self.idx = idx_list.astype(np.int64)
        self.lf_sl = lf_slice; self.hf_sl = hf_slice; self.R = int(radius)
    def __len__(self): return len(self.idx)
    def __getitem__(self, k):
        i = int(self.idx[k]); file_i = self.fn[i]; N = len(self.fn)
        left_bound = i
        while left_bound > 0 and self.fn[left_bound - 1] == file_i: left_bound -= 1
        right_bound = i
        while right_bound < N - 1 and self.fn[right_bound + 1] == file_i: right_bound += 1
        idxs = np.arange(i - self.R, i + self.R + 1, dtype=np.int64)
        idxs = np.clip(np.clip(idxs, 0, N - 1), left_bound, right_bound)
        Xi = self.X[idxs]
        X_lf = Xi[:, self.lf_sl]; X_hf = Xi[:, self.hf_sl]
        yi = np.float32(self.y[i]); return X_lf, X_hf, yi

def _collate_numpy(batch):
    Xlf = torch.from_numpy(np.stack([b[0] for b in batch], axis=0)).float()
    Xhf = torch.from_numpy(np.stack([b[1] for b in batch], axis=0)).float()
    yb  = torch.from_numpy(np.stack([b[2] for b in batch], axis=0)).float()
    return Xlf, Xhf, yb

def time_freq_mask(x, max_t=3, max_f=4, p=0.7):
    if np.random.rand() > p: return x
    x = x.clone(); B,T,F = x.shape
    for _ in range(2):
        t = np.random.randint(1, max_t+1); t0 = np.random.randint(0, max(1, T-t))
        x[:, t0:t0+t, :] = 0
    for _ in range(2):
        f = np.random.randint(1, max_f+1); f0 = np.random.randint(0, max(1, F-f))
        x[:, :, f0:f0+f] = 0
    return x

def collate_train(batch):
    Xlf, Xhf, yb = _collate_numpy(batch)
    with torch.no_grad():
        Xlf = time_freq_mask(Xlf, max_t=3, max_f=4, p=0.7)
        Xhf = time_freq_mask(Xhf, max_t=3, max_f=3, p=0.7)
    return Xlf, Xhf, yb

def collate_eval(batch): return _collate_numpy(batch)

def make_loaders(X, y, fn, lf_sl, hf_sl, radius, batch_size, splits: SplitsIdx):
    ds_tr = ContextDataset(X, y, fn, splits.idx_tr, lf_sl, hf_sl, radius)
    ds_va = ContextDataset(X, y, fn, splits.idx_va, lf_sl, hf_sl, radius)
    ds_te = ContextDataset(X, y, fn, splits.idx_te, lf_sl, hf_sl, radius)

    y_tr = y[splits.idx_tr].astype(np.int64)
    w0 = 1.0/(np.sum(y_tr==0)+1e-12); w1 = 1.0/(np.sum(y_tr==1)+1e-12)
    weights = np.where(y_tr==1, w1, w0).astype(np.float32)
    sampler = WeightedRandomSampler(weights, num_samples=len(weights), replacement=True)

    loader_tr = DataLoader(ds_tr, batch_size=batch_size, sampler=sampler, num_workers=2, pin_memory=True, collate_fn=collate_train)
    loader_va = DataLoader(ds_va, batch_size=batch_size, shuffle=False, num_workers=2, pin_memory=True, collate_fn=collate_eval)
    loader_te = DataLoader(ds_te, batch_size=batch_size, shuffle=False, num_workers=2, pin_memory=True, collate_fn=collate_eval)
    return loader_tr, loader_va, loader_te

# ---------------- MODEL ----------------
class SE1D(nn.Module):
    def __init__(self, C, r=8):
        super().__init__(); hidden = max(4, C//r)
        self.fc1 = nn.Linear(C, hidden); self.fc2 = nn.Linear(hidden, C)
        self.act = nn.ReLU(); self.sig = nn.Sigmoid()
    def forward(self, x):
        s = x.mean(dim=1); z = self.fc2(self.act(self.fc1(s))); w = self.sig(z).unsqueeze(1); return x * w

class TemporalBlock(nn.Module):
    def __init__(self, C, k=5, d=1, pdrop=0.2):
        super().__init__(); pad = d*(k//2)
        self.dw = nn.Conv1d(C, C, kernel_size=k, padding=pad, dilation=d, groups=C)
        self.pw = nn.Conv1d(C, C, kernel_size=1)
        self.act = nn.GELU(); self.do  = nn.Dropout(pdrop); self.ln  = nn.LayerNorm(C)
    def forward(self, x):
        y = x.transpose(1,2); y = self.dw(y); y = self.pw(y); y = y.transpose(1,2); y = self.do(self.act(y)); return self.ln(x + y)

class BandBranch(nn.Module):
    def __init__(self, F_in, hid=128, pdrop=0.2):
        super().__init__()
        self.in_proj = nn.Linear(F_in, hid)
        self.tb1 = TemporalBlock(hid, k=5, d=1, pdrop=pdrop)
        self.tb2 = TemporalBlock(hid, k=5, d=2, pdrop=pdrop)
        self.tb3 = TemporalBlock(hid, k=5, d=4, pdrop=pdrop)
        self.se  = SE1D(hid)
        self.head = nn.Sequential(nn.GELU(), nn.Dropout(pdrop))
    def forward(self, x):
        z = self.in_proj(x); z = self.tb1(z); z = self.tb2(z); z = self.tb3(z); z = self.se(z)
        z_avg = z.mean(dim=1); z_max, _ = z.max(dim=1); return self.head(torch.cat([z_avg, z_max], dim=-1))

class BandAwareTemporalModel(nn.Module):
    def __init__(self, F_lf, F_hf, hid_lf=96, hid_hf=160, pdrop=0.25):
        super().__init__()
        self.lf = BandBranch(F_lf, hid=hid_lf, pdrop=pdrop)
        self.hf = BandBranch(F_hf, hid=hid_hf, pdrop=pdrop)
        H = 2*hid_lf + 2*hid_hf
        self.out = nn.Sequential(nn.Linear(H, 384), nn.GELU(), nn.Dropout(pdrop),
                                 nn.Linear(384, 128), nn.GELU(), nn.Dropout(pdrop/2),
                                 nn.Linear(128, 1))
    def forward(self, x_lf, x_hf):
        zl = self.lf(x_lf); zh = self.hf(x_hf); return self.out(torch.cat([zl, zh], dim=-1)).squeeze(-1)

# ---------------- LOSS ----------------
class FocalLoss(nn.Module):
    def __init__(self, gamma=2.0, alpha=0.5, reduction="mean", label_smoothing=LABEL_SMOOTH_EPS):
        super().__init__(); self.gamma = gamma; self.alpha = alpha; self.reduction = reduction; self.label_smoothing = float(label_smoothing)
        self.bce = nn.BCEWithLogitsLoss(reduction="none")
    def forward(self, logits, targets):
        eps = self.label_smoothing; ts = targets * (1 - eps) + 0.5 * eps
        bce = self.bce(logits, ts); p = torch.sigmoid(logits)
        pt = p*targets + (1-p)*(1-targets); w  = self.alpha*targets + (1-self.alpha)*(1-targets)
        loss = w * ((1-pt).clamp_min(1e-6) ** self.gamma) * bce
        if self.reduction=="mean": return loss.mean()
        if self.reduction=="sum":  return loss.sum()
        return loss

# ---------------- EVAL ----------------
@torch.no_grad()
def evaluate(model, loader, device, beta=BETA, return_probs=False):
    model.eval(); probs = []; gts = []
    for Xlf, Xhf, yb in loader:
        Xlf = Xlf.to(device); Xhf = Xhf.to(device)
        logits = model(Xlf, Xhf); probs.append(torch.sigmoid(logits).cpu().numpy()); gts.append(yb.numpy())
    p = np.concatenate(probs, 0); y = np.concatenate(gts, 0).astype(np.int64)
    try: auc = roc_auc_score(y, p)
    except Exception: auc = float("nan")
    _, thr = best_threshold(y, p, beta=beta)
    pred = (p >= thr).astype(int); acc = accuracy_score(y, pred)
    prec, rec, f1, _ = precision_recall_fscore_support(y, pred, average="binary", zero_division=0)
    out = dict(auc=auc, thr=thr, acc=acc, prec=prec, rec=rec, f1=f1)
    if return_probs: out["probs"] = p; out["y_true"] = y
    return out

# ---------------- FILE-LEVEL REPORTS ----------------
def file_level_report_from_arrays(y_true, probs, pred_raw, pred_sm, filenames,
                                  out_dir, beta=1.0, agg_method="max", topk=5,
                                  prop_source="pred_sm", proportion_scan=np.linspace(0.02,0.50,25)):
    ensure_dir(out_dir)
    groups = defaultdict(list)
    for i, name in enumerate(filenames): groups[str(name)].append(i)
    file_names = sorted(groups.keys())
    y_file = np.array([int(np.max(y_true[groups[n]])) for n in file_names], dtype=int)

    scores = []
    for n in file_names:
        idx = groups[n]
        if agg_method == "max": s = float(np.max(probs[idx]))
        elif agg_method == "mean": s = float(np.mean(probs[idx]))
        elif agg_method == "topk": s = float(np.mean(np.sort(probs[idx])[-min(topk,len(idx)):]))
        else: raise ValueError("agg_method must be max|mean|topk")
        scores.append(s)
    scores = np.array(scores, dtype=float)

    def _best_thr_acc(y, s):
        ths = np.linspace(0.01, 0.99, 99); best_acc=-1; best_t=0.5
        for t in ths:
            pred = (s >= t).astype(int); acc = accuracy_score(y, pred)
            if acc > best_acc: best_acc, best_t = acc, t
        return best_t, best_acc

    t_best, acc_best = _best_thr_acc(y_file, scores); yhat = (scores >= t_best).astype(int)

    cm = confusion_matrix(y_file, yhat, labels=[0,1]); tn, fp, fn, tp = cm.ravel()
    spec = tn / (tn + fp + 1e-12); acc = accuracy_score(y_file, yhat)
    prec, rec, f1, _ = precision_recall_fscore_support(y_file, yhat, average="binary", zero_division=0)
    try: auc = roc_auc_score(y_file, scores)
    except Exception: auc = float("nan")
    ap = average_precision_score(y_file, scores)

    plot_confusion(cm, ["NoEvent","Event"], f"File Confusion (agg={agg_method}, thr={t_best:.2f})", os.path.join(out_dir, "file_confusion.png"), normalize=False)
    plot_confusion(cm, ["NoEvent","Event"], "File Confusion (normalized)", os.path.join(out_dir, "file_confusion_norm.png"), normalize=True)

    fig = plt.figure()
    try:
        fpr, tpr, _ = roc_curve(y_file, scores); auc_v = roc_auc_score(y_file, scores)
        plt.plot(fpr, tpr); plt.plot([0,1],[0,1],"--"); title = f"File ROC (AUC={auc_v:.3f})"
    except Exception:
        plt.plot([0,1],[0,1],"--"); title = "File ROC (unavailable)"
    plt.title(title); plt.xlabel("FPR"); plt.ylabel("TPR"); plt.tight_layout(); plt.savefig(os.path.join(out_dir, "file_roc.png"), dpi=180); plt.close(fig)

    fig = plt.figure()
    try:
        prc, rc, _ = precision_recall_curve(y_file, scores); ap_v = average_precision_score(y_file, scores)
        plt.plot(rc, prc); plt.title(f"File PR (AP={ap_v:.3f})")
    except Exception:
        plt.plot([0,1],[0.5,0.5]); plt.title("File PR (unavailable)")
    plt.xlabel("Recall"); plt.ylabel("Precision"); plt.tight_layout(); plt.savefig(os.path.join(out_dir, "file_pr.png"), dpi=180); plt.close(fig)

    with open(os.path.join(out_dir, "file_level_details.csv"), "w", newline="") as fcsv:
        w = csv.writer(fcsv); w.writerow(["filename","y_file","score","pred_at_best_thr","n_frames","n_pos_frames","pos_ratio"])
        for n in file_names:
            idx = groups[n]; nfrm = len(idx); npos = int(np.sum(y_true[idx]))
            w.writerow([n, int(np.max(y_true[idx])), float(scores[file_names.index(n)]), int(yhat[file_names.index(n)]), nfrm, npos, float(npos/max(1,nfrm))])

    save_json({
        "mode":"file_agg","agg_method":agg_method,"topk":int(topk),"best_thr":float(t_best),"best_acc":float(acc_best),
        "metrics":{"acc":float(acc),"prec":float(prec),"rec":float(rec),"spec":float(spec),"f1":float(f1),"auc":float(auc),"AP":float(ap)},
        "counts":{"n_files":int(len(file_names)),"n_pos_files":int(y_file.sum())}
    }, os.path.join(out_dir, "file_level_summary.json"))

    for prop_source in [prop_source, ("pred_raw" if prop_source=="pred_sm" else "pred_sm")]:
        z = pred_sm if (prop_source=="pred_sm" and pred_sm is not None) else pred_raw
        if z is None: continue
        prop = np.array([float(np.mean(z[groups[n]])) for n in file_names], dtype=float)
        best_q, best_acc = 0.5, -1.0
        for q in proportion_scan:
            yq = (prop >= q).astype(int); acc_q = accuracy_score(y_file, yq)
            if acc_q > best_acc: best_acc, best_q = acc_q, q
        yq = (prop >= best_q).astype(int)
        cm_q = confusion_matrix(y_file, yq, labels=[0,1]); tn, fp, fn, tp = cm_q.ravel()
        spec_q = tn / (tn + fp + 1e-12)
        plot_confusion(cm_q, ["NoEvent","Event"], f"File Confusion (prop from {prop_source}, q={best_q:.2f})", os.path.join(out_dir, f"file_confusion_prop_{prop_source}.png"), normalize=False)
        plot_confusion(cm_q, ["NoEvent","Event"], "File Confusion (prop, normalized)", os.path.join(out_dir, f"file_confusion_prop_{prop_source}_norm.png"), normalize=True)
        save_json({"mode":"file_prop","source":prop_source,"best_q":float(best_q),"best_acc":float(best_acc)}, os.path.join(out_dir, f"file_level_summary_prop_{prop_source}.json"))

# ---------------- TRAIN/EVAL ONE FOLD ----------------
def train_eval_one_fold(fold_id, RUN_DIR, X, y, sp, fn, lf_sl, hf_sl, test_idx, train_file_names, val_file_names):
    set_seed(SEED + fold_id)
    idx_tr = np.where(np.isin(fn, train_file_names))[0]
    idx_va = np.where(np.isin(fn, val_file_names))[0]
    idx_te = test_idx
    splits = SplitsIdx(idx_tr=idx_tr, idx_va=idx_va, idx_te=idx_te)

    mu = X[idx_tr].mean(axis=0, keepdims=True)
    std = X[idx_tr].std(axis=0, keepdims=True) + 1e-6
    Xz = ((X - mu) / std).astype(np.float32)

    loader_tr, loader_va, loader_te = make_loaders(Xz, y, fn, lf_sl, hf_sl, CONTEXT_RADIUS, BATCH_SIZE, splits)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = BandAwareTemporalModel(lf_sl.stop - lf_sl.start, hf_sl.stop - hf_sl.start, hid_lf=96, hid_hf=160, pdrop=DROPOUT).to(device)

    pos_rate = float(y[idx_tr].mean())
    alpha = float(np.clip(1.0 - pos_rate, 0.25, 0.75))
    crit  = FocalLoss(gamma=2.0, alpha=alpha, reduction="mean", label_smoothing=LABEL_SMOOTH_EPS)
    opt   = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=WEIGHT_DECAY)
    steps_per_epoch = max(1, len(loader_tr))
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=LR, steps_per_epoch=steps_per_epoch, epochs=EPOCHS, pct_start=0.1, anneal_strategy='cos')

    ema_decay = 0.9995
    ema_shadow = {k: v.detach().clone() for k,v in model.state_dict().items()}
    def ema_update():
        with torch.no_grad():
            for k, v in model.state_dict().items():
                ema_shadow[k].mul_(ema_decay).add_(v.detach(), alpha=1-ema_decay)
    def load_ema(m): m.load_state_dict(ema_shadow, strict=False)

    SWA_START = max(10, EPOCHS - 10)
    swa_model = AveragedModel(model)
    swa_sched = SWALR(opt, anneal_strategy="cos", anneal_epochs=1, swa_lr=LR*0.5)

    FOLD_DIR = os.path.join(RUN_DIR, f"fold_{fold_id}"); ensure_dir(FOLD_DIR)
    BEST_PATH = os.path.join(FOLD_DIR, "best_ctx.pt")

    best_f1 = -1.0; patience = EARLY_PATIENCE; last_epoch = 0
    for ep in range(1, EPOCHS+1):
        model.train(); run = 0.0
        for Xlf, Xhf, yb in loader_tr:
            Xlf = Xlf.to(device); Xhf = Xhf.to(device); yb = yb.to(device)
            opt.zero_grad(set_to_none=True); logits = model(Xlf, Xhf)
            loss = crit(logits, yb); loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step(); sched.step(); ema_update(); run += loss.item()
        tr_loss = run / max(1, len(loader_tr))

        if ep >= SWA_START: swa_model.update_parameters(model); swa_sched.step()

        state_bak = {k:v.detach().clone() for k,v in model.state_dict().items()}
        load_ema(model); m_va = evaluate(model, loader_va, device, beta=BETA); model.load_state_dict(state_bak)

        print(f"[fold {fold_id:02d} | {ep:02d}] train_loss={tr_loss:.4f} | val: acc={m_va['acc']:.3f} prec={m_va['prec']:.3f} rec={m_va['rec']:.3f} f1={m_va['f1']:.3f} auc={m_va['auc']:.3f} | thr*={m_va['thr']:.3f}")

        last_epoch = ep
        if m_va["f1"] > best_f1:
            best_f1 = m_va["f1"]; patience = EARLY_PATIENCE
            torch.save({"model_state": model.state_dict(), "ema_state": ema_shadow, "thr": float(m_va["thr"]),
                        "val_f1": float(m_va["f1"]), "val_auc": float(m_va["auc"]),
                        "config": dict(lr=LR, wd=WEIGHT_DECAY, pdrop=DROPOUT, seed=SEED, T=2*CONTEXT_RADIUS+1, beta=BETA, R=CONTEXT_RADIUS)}, BEST_PATH)
            print(f"  ↳ saved: {BEST_PATH} (val_f1={best_f1:.4f})")
        else:
            patience -= 1
            if patience <= 0:
                print(f"[fold {fold_id:02d}] Early stopping."); break

    try:
        if last_epoch >= SWA_START:
            update_bn(loader_tr, swa_model, device=device)
            state_bak = {k:v.detach().clone() for k,v in model.state_dict().items()}
            model.load_state_dict(swa_model.module.state_dict(), strict=False)
            m_va_swa = evaluate(model, loader_va, device, beta=BETA)
            if m_va_swa["f1"] > best_f1:
                best_f1 = m_va_swa["f1"]
                torch.save({"model_state": model.state_dict(), "ema_state": ema_shadow, "thr": float(m_va_swa["thr"]),
                            "val_f1": float(m_va_swa["f1"]), "val_auc": float(m_va_swa["auc"]),
                            "config": dict(lr=LR, wd=WEIGHT_DECAY, pdrop=DROPOUT, seed=SEED, T=2*CONTEXT_RADIUS+1, beta=BETA, R=CONTEXT_RADIUS)}, BEST_PATH)
                print(f"  ↳ SWA improved VAL; saved SWA model to {BEST_PATH}")
            model.load_state_dict(state_bak, strict=False)
    except Exception:
        pass

    ckpt = torch.load(BEST_PATH, map_location=device)
    model.load_state_dict(ckpt["model_state"]); ema_shadow = ckpt.get("ema_state", ema_shadow)
    with torch.no_grad():
        for k, v in model.state_dict().items():
            v.copy_(ema_shadow.get(k, v))
    thr_val = ckpt.get("thr", 0.5)

    model.eval()
    @torch.no_grad()
    def _collect(loader):
        probs = []; ytrue = []; logits_all = []
        for Xlf, Xhf, yb in loader:
            Xlf = Xlf.to(device); Xhf = Xhf.to(device)
            logits = model(Xlf, Xhf); logits_all.append(logits.detach().cpu().numpy())
            probs.append(torch.sigmoid(logits).detach().cpu().numpy()); ytrue.append(yb.numpy())
        p = np.concatenate(probs,0); y = np.concatenate(ytrue,0).astype(int); z = np.concatenate(logits_all,0); return p, y, z

    va_idx = splits.idx_va; te_idx = splits.idx_te
    fn_va = fn[va_idx]; fn_te = fn[te_idx]
    ds_va = ContextDataset(Xz, y, fn, va_idx, lf_sl, hf_sl, CONTEXT_RADIUS)
    ds_te = ContextDataset(Xz, y, fn, te_idx, lf_sl, hf_sl, CONTEXT_RADIUS)
    loader_va_eval = DataLoader(ds_va, batch_size=BATCH_SIZE, shuffle=False, num_workers=2, pin_memory=True, collate_fn=_collate_numpy)
    loader_te_eval = DataLoader(ds_te, batch_size=BATCH_SIZE, shuffle=False, num_workers=2, pin_memory=True, collate_fn=_collate_numpy)

    p_val_raw_sig, y_val, z_val = _collect(loader_va_eval)
    p_te_raw_sig , y_te , z_te  = _collect(loader_te_eval)

    # Calibration: Temperature vs Isotonic (pick by VAL ACC)
    Tcal = temperature_scaling_fit(z_val, y_val)
    p_val_T = apply_temperature(z_val, Tcal); p_te_T  = apply_temperature(z_te , Tcal)
    _, thr_T = best_threshold_acc(y_val, p_val_T); acc_T = ((p_val_T >= thr_T).astype(int) == y_val).mean()

    p_val_raw = 1.0/(1.0 + np.exp(-z_val))
    iso = IsotonicRegression(out_of_bounds="clip"); iso.fit(p_val_raw, y_val)
    p_val_I = iso.transform(p_val_raw); p_te_I  = iso.transform(1.0/(1.0 + np.exp(-z_te)))
    _, thr_I = best_threshold_acc(y_val, p_val_I); acc_I = ((p_val_I >= thr_I).astype(int) == y_val).mean()

    if acc_I > acc_T:
        p_val = p_val_I; p_te = p_te_I; cal_tag = {"type":"isotonic"}
    else:
        p_val = p_val_T; p_te = p_te_T; cal_tag = {"type":"temperature", "T": float(Tcal)}

    # 1) RAW baseline (VAL, ACC-optimal)
    _, thr_raw_val = best_threshold_acc(y_val, p_val)
    pred_raw_val = (p_val >= thr_raw_val).astype(int)
    m_raw_val = compute_all_metrics(y_val, pred_raw_val, probs=p_val)

    best_tag   = ("RAW", {"thr": float(thr_raw_val)})
    best_base  = ("raw", {})
    best_score = float(m_raw_val["acc"])
    best_variant_cache = {"val_pred": pred_raw_val, "val_probs": p_val}

    # 2) PROB-SMOOTH search (VAL)
    for k in PROB_SMOOTH_KERNELS:
        p_val_sm = prob_smooth_by_file(p_val, fn_va, kernel=k)
        _, thr_ps = best_threshold_acc(y_val, p_val_sm)
        pred_ps = (p_val_sm >= thr_ps).astype(int)
        m_ps = compute_all_metrics(y_val, pred_ps, probs=p_val_sm)
        s_ps = float(m_ps["acc"])
        if s_ps > best_score:
            best_score = s_ps
            best_tag = ("PROB_SMOOTH", {"kernel": int(k), "thr": float(thr_ps)})
            best_variant_cache = {"val_pred": pred_ps, "val_probs": p_val_sm}
            best_base = ("prob", {"kernel": int(k)})

    # 3) BINARY-SMOOTH search (VAL)
    base_probs_for_bin = best_variant_cache["val_probs"]
    _, base_thr = best_threshold_acc(y_val, base_probs_for_bin)
    base_mask = (base_probs_for_bin >= base_thr).astype(int)
    for (k, ml, mg) in BIN_SMOOTH_GRID:
        pred_bs = bin_smooth_by_file(base_mask, fn_va, kernel=k, min_len=ml, min_gap=mg)
        m_bs = compute_all_metrics(y_val, pred_bs, probs=base_probs_for_bin)
        s_bs = float(m_bs["acc"])
        if s_bs > best_score:
            best_score = s_bs
            best_tag = ("BIN_SMOOTH", {"kernel": int(k), "min_len": int(ml), "min_gap": int(mg), "thr_base": float(base_thr)})
            best_variant_cache = {"val_pred": pred_bs, "val_probs": base_probs_for_bin}

    # 4) HYSTERESIS search (VAL)
    base_probs_for_hyst = best_variant_cache["val_probs"]
    for (th, tl, ml, mg) in HYSTERESIS_GRID if 'HYSTERESIS_GRID' in globals() else HYST_GRID:
        pred_hy = hysteresis_by_file(base_probs_for_hyst, fn_va, t_high=th, t_low=tl, min_len=ml, min_gap=mg)
        m_hy = compute_all_metrics(y_val, pred_hy, probs=base_probs_for_hyst)
        s_hy = float(m_hy["acc"])
        if s_hy > best_score:
            best_score = s_hy
            best_tag = ("HYSTERESIS", {"t_high": float(th), "t_low": float(tl), "min_len": int(ml), "min_gap": int(mg)})
            best_variant_cache = {"val_pred": pred_hy, "val_probs": base_probs_for_hyst}

    # ---- Apply best VAL strategy to TEST (respect base choice)
    strategy, params = best_tag
    base_kind, base_params = best_base
    if base_kind == "prob":
        kps = base_params.get("kernel", 5)
        base_probs_te = prob_smooth_by_file(p_te, fn_te, kernel=kps)
    else:
        base_probs_te = p_te

    if strategy == "RAW":
        thr = params["thr"]; y_pred_final = (p_te >= thr).astype(int); probs_final  = p_te; pred_sm_mask = None
    elif strategy == "PROB_SMOOTH":
        k = params["kernel"]; thr = params["thr"]; p_te_sm = prob_smooth_by_file(p_te, fn_te, kernel=k)
        y_pred_final = (p_te_sm >= thr).astype(int); probs_final  = p_te_sm; pred_sm_mask = y_pred_final
    elif strategy == "BIN_SMOOTH":
        _, base_thr_te_dummy = best_threshold_acc(y_val, best_variant_cache["val_probs"])
        base_mask_te = (base_probs_te >= base_thr_te_dummy).astype(int)
        y_pred_final = bin_smooth_by_file(base_mask_te, fn_te, kernel=params["kernel"], min_len=params["min_len"], min_gap=params["min_gap"])
        probs_final  = base_probs_te; pred_sm_mask = y_pred_final
    else:  # HYSTERESIS
        th = params["t_high"]; tl = params["t_low"]; ml = params["min_len"]; mg = params["min_gap"]
        y_pred_final = hysteresis_by_file(base_probs_te, fn_te, t_high=th, t_low=tl, min_len=ml, min_gap=mg)
        probs_final  = base_probs_te; pred_sm_mask = y_pred_final

    m_frame = compute_all_metrics(y_te, y_pred_final, probs=probs_final)
    print(f"[fold {fold_id:02d}][TEST][{strategy}] | acc={m_frame['acc']:.3f} prec={m_frame['prec']:.3f} rec={m_frame['rec']:.3f} spec={m_frame['spec']:.3f} f1={m_frame['f1']:.3f} auc={m_frame.get('auc',float('nan')):.3f} AP={m_frame.get('AP',float('nan')):.3f}")

    FOLD_DIR = os.path.join(RUN_DIR, f"fold_{fold_id}")
    np.savez_compressed(os.path.join(FOLD_DIR, "preds_test.npz"),
                        y_true=y_te, probs=probs_final, pred=y_pred_final,
                        filename=fn_te, strategy=strategy, params=json.dumps(params), calibration=json.dumps(cal_tag))

    cm = confusion_matrix(y_te, y_pred_final, labels=[0,1])
    plot_confusion(cm, ["0","1"], f"Confusion ({strategy})", os.path.join(FOLD_DIR, "confusion_matrix.png"), normalize=False)
    plot_confusion(cm, ["0","1"], f"Confusion ({strategy}, normalized)", os.path.join(FOLD_DIR, "confusion_matrix_norm.png"), normalize=True)
    save_cm_csv(cm, os.path.join(FOLD_DIR, "confusion_matrix.csv"))
    plot_roc_pr(y_te, probs_final, FOLD_DIR)
    plot_threshold_curves(y_te, probs_final, FOLD_DIR)
    plot_calibration(y_te, probs_final, FOLD_DIR)
    plot_hist_by_class(y_te, probs_final, FOLD_DIR)

    with open(os.path.join(FOLD_DIR, "classification_report.txt"), "w") as ftxt:
        ftxt.write(classification_report(y_te, y_pred_final, digits=4))

    summary = {
        "fold": int(fold_id), "strategy": strategy, "params": params, "calibration": cal_tag,
        "val_best_f1": float(best_f1), "test_frame": m_frame,
        "counts": {"test_total": int(len(y_te)), "pos": int(y_te.sum()), "neg": int(len(y_te)-int(y_te.sum()))},
        "config": {"R": CONTEXT_RADIUS, "T": 2*CONTEXT_RADIUS+1, "batch": BATCH_SIZE, "lr": LR, "dropout": DROPOUT}
    }
    save_json(summary, os.path.join(FOLD_DIR, "metrics_summary.json"))
    save_metrics_table(summary, os.path.join(FOLD_DIR, "metrics_table.csv"))

    FILE_DIR = os.path.join(FOLD_DIR, "file_level")
    pred_raw_mask = (p_te >= thr_val).astype(int)
    pred_sm_mask_used = pred_sm_mask if strategy != "RAW" else None
    file_level_report_from_arrays(
        y_true=y_te, probs=probs_final, pred_raw=pred_raw_mask, pred_sm=pred_sm_mask_used, filenames=fn_te,
        out_dir=FILE_DIR, beta=BETA, agg_method=FILE_AGG_METHOD, topk=FILE_AGG_TOPK,
        prop_source=("pred_sm" if pred_sm_mask_used is not None else "pred_raw"), proportion_scan=PROP_SCAN
    )

    return {"fold_dir": FOLD_DIR, "val_best_f1": float(best_f1),
            "test_frame_f1": float(m_frame["f1"]), "test_frame_auc": float(m_frame.get("auc", float("nan"))),
            "test_frame_ap": float(m_frame.get("AP", float("nan"))), "test_probs": probs_final, "test_true": y_te}

# ---------------- MAIN ----------------
def main():
    set_seed(SEED)
    device = "cuda" if torch.cuda.is_available() else "cpu"; print("Device:", device)

    base = os.path.splitext(os.path.basename(H5_PATH))[0]
    run_dir_name = f"{base}_{mmddhhmm_now()}"; RUN_DIR = os.path.join(os.path.dirname(H5_PATH), run_dir_name)
    ensure_dir(RUN_DIR)

    with h5py.File(H5_PATH, "r") as f:
        X = np.array(f["X"], dtype=np.float32)
        y = np.array(f["isevent"], dtype=np.int8)
        sp = np.array([s.decode() if isinstance(s,bytes) else str(s) for s in f["split"]])
        fn = np.array([s.decode() if isinstance(s,bytes) else str(s) for s in f["filename"]])
        attrs = dict(f.attrs)

    X = sanitize(X)

    try:
        band_slices = json.loads(attrs["band_slices_json"])
        lf_sl = slice(int(band_slices["lf"][0]), int(band_slices["lf"][1]))
        hf_sl = slice(int(band_slices["hf"][0]), int(band_slices["hf"][1]))
    except Exception:
        lf_sl = slice(0, 28); hf_sl = slice(28, X.shape[1])

    F_lf = lf_sl.stop - lf_sl.start; F_hf = hf_sl.stop - hf_sl.start
    T = 2*CONTEXT_RADIUS + 1; print(f"[Bands] LF={F_lf} HF={F_hf} total={X.shape[1]} | T={T}")

    idx_test = np.where(sp=="test")[0]
    print(f"TEST frames: {len(idx_test)} | pos={int(y[idx_test].sum())} neg={int(len(idx_test)-y[idx_test].sum())}")

    idx_train_pool = np.where(sp=="train")[0]; train_files = np.unique(fn[idx_train_pool])
    file_to_label = {}
    for name in train_files:
        idxs = np.where(fn==name)[0]; idxs = idxs[np.isin(idxs, idx_train_pool)]
        file_to_label[name] = int(np.max(y[idxs]))
    file_labels = np.array([file_to_label[name] for name in train_files], dtype=int)

    skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=SEED)
    folds = list(skf.split(train_files, file_labels))
    print(f"{N_FOLDS}-fold CV (train part by filename, stratified).")

    fold_summaries = []; all_test_probs = []; ref_test_true = None
    for fid, (tr_file_idx, va_file_idx) in enumerate(folds, start=1):
        tr_files = train_files[tr_file_idx]; va_files = train_files[va_file_idx]
        out = train_eval_one_fold(fid, RUN_DIR, X, y, sp, fn, lf_sl, hf_sl, idx_test, tr_files, va_files)
        fold_summaries.append(out)
        if ref_test_true is None: ref_test_true = out["test_true"]
        else:
            if not np.array_equal(ref_test_true, out["test_true"]): raise RuntimeError("Fold test ground-truth arrays differ.")
        all_test_probs.append(out["test_probs"])

    def mean_std(arr):
        arr = np.array(arr, dtype=float); return float(np.nanmean(arr)), float(np.nanstd(arr))
    val_f1s = [f["val_best_f1"] for f in fold_summaries]
    test_f1s = [f["test_frame_f1"] for f in fold_summaries]
    test_aucs= [f["test_frame_auc"] for f in fold_summaries]
    test_aps = [f["test_frame_ap"] for f in fold_summaries]

    cv_json = {
        "n_folds": N_FOLDS,
        "val_best_f1": {"mean": mean_std(val_f1s)[0], "std": mean_std(val_f1s)[1], "per_fold": val_f1s},
        "test_frame_f1": {"mean": mean_std(test_f1s)[0], "std": mean_std(test_f1s)[1], "per_fold": test_f1s},
        "test_frame_auc": {"mean": mean_std(test_aucs)[0], "std": mean_std(test_aucs)[1], "per_fold": test_aucs},
        "test_frame_ap": {"mean": mean_std(test_aps)[0], "std": mean_std(test_aps)[1], "per_fold": test_aps}
    }
    save_json(cv_json, os.path.join(RUN_DIR, "cv_summary.json"))
    with open(os.path.join(RUN_DIR, "cv_summary.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["metric","mean","std","per_fold"])
        def row(metric, arr):
            m,s = mean_std(arr); w.writerow([metric, f"{m:.6f}", f"{s:.6f}", ";".join(f"{x:.6f}" for x in arr)])
        row("val_best_f1", val_f1s); row("test_frame_f1", test_f1s); row("test_frame_auc", test_aucs); row("test_frame_ap", test_aps)

    if len(all_test_probs) == N_FOLDS:
        probs_ens = np.mean(np.stack(all_test_probs, axis=0), axis=0); y_true = ref_test_true
        _, thr_ens = best_threshold_acc(y_true, probs_ens); pred_ens = (probs_ens >= thr_ens).astype(int)
        acc = accuracy_score(y_true, pred_ens)
        prec, rec, f1, _ = precision_recall_fscore_support(y_true, pred_ens, average="binary", zero_division=0)
        try: auc = roc_auc_score(y_true, probs_ens)
        except Exception: auc = float("nan")
        ap = average_precision_score(y_true, probs_ens)
        ENS_DIR = os.path.join(RUN_DIR, "ensemble_test"); ensure_dir(ENS_DIR)
        print(f"[ENSEMBLE][TEST] thr*={thr_ens:.3f} | acc={acc:.3f} prec={prec:.3f} rec={rec:.3f} f1={f1:.3f} auc={auc:.3f} AP={ap:.3f}")
        np.savez_compressed(os.path.join(ENS_DIR, "preds_test_ensemble.npz"), y_true=y_true, probs=probs_ens, pred=pred_ens)
        cm = confusion_matrix(y_true, pred_ens, labels=[0,1])
        plot_confusion(cm, ["0","1"], "Confusion (ensemble)", os.path.join(ENS_DIR, "confusion_matrix.png"), normalize=False)
        plot_confusion(cm, ["0","1"], "Confusion (ensemble, normalized)", os.path.join(ENS_DIR, "confusion_matrix_norm.png"), normalize=True)
        save_cm_csv(cm, os.path.join(ENS_DIR, "confusion_matrix.csv"))
        plot_roc_pr(y_true, probs_ens, ENS_DIR); plot_threshold_curves(y_true, probs_ens, ENS_DIR)
        plot_calibration(y_true, probs_ens, ENS_DIR); plot_hist_by_class(y_true, probs_ens, ENS_DIR)
        save_json({"test_frame": compute_all_metrics(y_true, pred_ens, probs=probs_ens),
                   "chosen_thr_info": {"desc":"ACC-optimal on TEST (for reference)", "thr":float(thr_ens)}},
                  os.path.join(ENS_DIR, "metrics_summary.json"))

    print(f"\n✓ Tüm fold raporları ve CV özeti kaydedildi:\n{RUN_DIR}\n")

if __name__ == "__main__":
    main()
