import os, glob, warnings, numpy as np
import matplotlib.pyplot as plt
import librosa, soundfile as sf
from IPython.display import display
from sklearn.metrics import accuracy_score, precision_recall_fscore_support

# --- tek sefer render için: ---
plt.ioff()
# Colab'ta açık figürlerin yeniden render edilmesini engellemek için:
#from IPython import get_ipython
#get_ipython().run_line_magic("config", "InlineBackend.close_figures = True")

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))   # ML/
OUT       = os.environ.get("CELIK_OUT_DIR", HERE)
RUN_DIR   = os.path.join(OUT, "cwt10ms_new2010_dp4/all_2010_dp4_event50_09091808/")
DATA_DIR  = os.environ.get("BS_DATA_DIR", os.path.join(PROJECT_ROOT, "datasets", "bowel-sounds", "data"))
WAV_LIST  = ["242_c.wav", "0_p.wav","346_c.wav","161_a.wav"]   # istediğin dosyaları ekle
DURATION_SEC = 2.0

warnings.filterwarnings("ignore")
plt.rcParams["figure.dpi"] = 150

def load_preds(run_dir):
    ens = os.path.join(run_dir, "ensemble_test", "preds_test_ensemble.npz")
    if os.path.isfile(ens):
        dat = np.load(ens, allow_pickle=True)
        fold_paths = sorted(glob.glob(os.path.join(run_dir, "fold_*", "preds_test.npz")))
        ref = np.load(fold_paths[0], allow_pickle=True)
        return dat["y_true"].astype(int), dat["pred"].astype(int), ref["filename"]
    fold_paths = sorted(glob.glob(os.path.join(run_dir, "fold_*", "preds_test.npz")))
    dat = np.load(fold_paths[0], allow_pickle=True)
    return dat["y_true"].astype(int), dat["pred"].astype(int), dat["filename"]

def file_indices(fname_arr, target):
    names = np.array([s.decode() if isinstance(s, bytes) else str(s) for s in fname_arr])
    return np.where(names == target)[0]

def load_audio_2s(path, target_sec=2.0):
    try:
        x, sr = sf.read(path, always_2d=False)
        if x.ndim > 1: x = x.mean(axis=1)
    except Exception:
        x, sr = librosa.load(path, sr=None, mono=True)
    need = int(round(target_sec * sr))
    if len(x) >= need: x = x[:need]
    else: x = np.pad(x, (0, need - len(x)))
    t = np.linspace(0, target_sec, num=len(x), endpoint=False)
    return x, sr, t

def metrics(y, p):
    acc = accuracy_score(y, p)
    pr, rc, f1, _ = precision_recall_fscore_support(y, p, average="binary", zero_division=0)
    return acc, pr, rc, f1

def nice_ax(ax):
    ax.grid(True, ls="--", lw=0.5, alpha=0.5)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

# ---- MAIN ----
y_all, p_all, fn_all = load_preds(RUN_DIR)

for wav in WAV_LIST:
    idx = file_indices(fn_all, wav)
    if idx.size == 0:
        print(f"[WARN] Test frame bulunamadı: {wav}")
        continue

    y = y_all[idx]; p = p_all[idx]
    n_frames = len(idx)
    t_frames = np.linspace(0, DURATION_SEC, num=n_frames, endpoint=False)

    acc, pr, rc, f1 = metrics(y, p)
    print(f"[{wav}] frames={n_frames} | ACC={acc:.4f} Prec={pr:.4f} Rec={rc:.4f} F1={f1:.4f}")

    x, sr, t_audio = load_audio_2s(os.path.join(DATA_DIR, wav), DURATION_SEC)
    extent = [0, DURATION_SEC, 0, 1]
    gt_img   = y[np.newaxis, :]
    pred_img = p[np.newaxis, :]

    fig = plt.figure(figsize=(12, 5.6))
    gs = fig.add_gridspec(3, 1, height_ratios=[3.0, 0.8, 0.8], hspace=0.25)

    ax0 = fig.add_subplot(gs[0,0])
    ax0.plot(t_audio, x, lw=0.8)
    ax0.set_xlim(0, DURATION_SEC)
    ax0.set_ylabel("Amplitude")
    ##ax0.set_title(f"{wav}  |  Frames: {n_frames} • hop≈{(DURATION_SEC/n_frames)*1000:.1f} ms")
    ax0.set_title(f"{wav}  |  Frames: {n_frames}")
    nice_ax(ax0)

    ax1 = fig.add_subplot(gs[1,0], sharex=ax0)
    ax1.imshow(gt_img, aspect="auto", extent=extent, origin="lower", vmin=0, vmax=1, cmap="Greens")
    ax1.set_yticks([]); ax1.set_ylabel("GT"); nice_ax(ax1)

    ax2 = fig.add_subplot(gs[2,0], sharex=ax0)
    ax2.imshow(pred_img, aspect="auto", extent=extent, origin="lower", vmin=0, vmax=1, cmap="Purples")
    ax2.set_yticks([]); ax2.set_ylabel("Pred"); ax2.set_xlabel("Time (s)"); nice_ax(ax2)

    plt.tight_layout()

    output_dir = os.path.join(RUN_DIR, "audio_visualizations")
    os.makedirs(output_dir, exist_ok=True)

    output_path = os.path.join(
        output_dir,
        wav.replace(".wav", "_visualization.png")
    )

    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    print(f"Saved: {output_path}")

    plt.close(fig)
