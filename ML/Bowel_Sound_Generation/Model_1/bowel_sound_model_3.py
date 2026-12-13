"""
Bowel Sound Model v3
====================
Implementation of Du, X. et al. (2018) "A mathematical model of bowel sound
generation", J. Acoust. Soc. Am. 144, EL485-EL491, extended into a
synthetic-dataset generator.

Structure
---------
Part A  Paper equations (Eq. 2-6) and the Sec. 3.2 / Fig. 3 recipe.
Part B  Unified clip generator for building a dataset. ONE engine (Eq. 6)
        for all four types; the class is set by the CIT ratio, which is the
        paper's own central claim (Table 1 / Fig. 3):
            HS  : CIT ratio 0   - 0.2
            CRS : CIT ratio 0.2 - 0.8
            MB  : CIT ratio 0.8 - min(5, 0.1 s / Td)   (CIT < 100 ms)
            SB  : a single isolated IWC

Every clip has the SAME length (cfg.clip_len); the event sits at a random
position inside it, with silence elsewhere. Clips are returned CLEAN
(no noise) together with metadata; noise is added in a separate step.

Anti-shortcut design: everything that is not part of a class's definition
(base frequency, IWC duration and shape, jitter, chirp, broadband fraction,
amplitude profile, position in clip, clip length, normalisation) is drawn
from the SAME distribution for every class. Only the CIT ratio, the event
duration (Table 1) and the number of IWCs differ between classes.

Notation (paper):
    IWC  individual wave component     Td   IWC duration (to 1% decay)
    PI   pressure index (pm)           E,b  envelope index / shape index
    CQ   component quantity (N)        fiwc resonant frequency
    CIT  component interval time (T_i)
"""

from dataclasses import dataclass, asdict
import numpy as np
from scipy.signal import butter, sosfilt

MODEL_VERSION = "3.0"   # frozen; bump on ANY change to the generator or defaults

CLASSES = ("SB", "MB", "CRS", "HS")

# Table 1 of the paper. Durations in seconds.
TABLE1 = {
    "SB":  {"duration": (0.018, 0.058), "cit_ratio": None},
    "MB":  {"duration": (0.100, 1.030), "cit_ratio": (0.8, 5.0)},
    "CRS": {"duration": (0.119, 1.637), "cit_ratio": (0.2, 0.8)},
    "HS":  {"duration": (0.073, 0.763), "cit_ratio": (0.0, 0.2)},
}


# =====================================================================
# Part A: paper equations
# =====================================================================
def compute_fiwc(k, M, C):
    """Eq. (3): damped natural frequency of M x'' + C x' + K x = p,
    f = 1/(2 pi) * sqrt(k/M - (C/2M)^2). (Not used by the generator,
    which sets fiwc directly, as the paper does in its simulations.)"""
    inside = k / M - (C / (2 * M)) ** 2
    if inside < 0:
        raise ValueError("Over-damped: no oscillatory solution.")
    return np.sqrt(inside) / (2 * np.pi)


def iwc_envelope(t_rel, pm, E, b, normalize_envelope=True):
    """Eq. (4): A(t) = pm * exp(-E/t) / t^b, for t > 0 (0 otherwise).

    Peak is at t = E/b. With normalize_envelope=True the shape is scaled so
    its peak equals pm exactly, so pm controls loudness independently of
    E and b (the raw peak varies by orders of magnitude with duration).
    Computed in the log domain to avoid overflow.
    """
    t_rel = np.asarray(t_rel, dtype=float)
    A = np.zeros_like(t_rel)
    m = t_rel > 0
    ts = np.clip(t_rel[m], 1e-9, None)
    log_A = -E / ts - b * np.log(ts)
    if normalize_envelope:
        log_A -= -b * (1.0 + np.log(E / b))  # subtract log of the peak value
    A[m] = pm * np.exp(log_A)
    return A


def calibrate_envelope(t_peak, t_decay, decay_ratio=0.01):
    """Solve Eq. (4) for (E, b) so the envelope peaks at t_peak and has
    fallen to decay_ratio of the peak at t_decay.

    With r = t_peak / t_decay:  b = ln(decay_ratio) / ((1 - r) + ln r),
    E = b * t_peak.  b depends only on r, so the shape is scale-invariant.

    Why this is needed: the paper's Fig. 1(f) values (E=1, b=5) would peak
    at E/b = 200 ms, contradicting the stated 3.5 ms peak. Its Fig. 4
    values (E=0.0495, b=11) are self-consistent (peak 4.5 ms, 1% by ~13 ms),
    i.e. peak fraction ~0.34. Fig. 1(f)'s stated timing gives ~0.15.
    The generator samples peak fractions between these two.
    """
    if not 0 < t_peak < t_decay:
        raise ValueError("Require 0 < t_peak < t_decay.")
    r = t_peak / t_decay
    b = np.log(decay_ratio) / ((1 - r) + np.log(r))
    return b * t_peak, b


def onsets_from_cit(CIT):
    """Eq. (5): t_i = sum_{k<=i} T_k."""
    return np.cumsum(np.asarray(CIT, dtype=float))


def _render_iwc(buf, fs, onset, Td, f, pm, E, b, chirp=0.0, phase=0.0,
                env2_buf=None, bb_ratio=0.0, support_mult=3.0):
    """Eq. (2) for one IWC, added in place into `buf`.

    Only samples in [onset, onset + support_mult*Td] are computed (the
    envelope is < ~1e-3 of peak beyond 3 Td for all shapes used), which
    makes long, dense clips (HS: hundreds of IWCs) fast.

    chirp : relative frequency change over one Td (0 = paper's pure sine).
    env2_buf / bb_ratio : optional broadband part, see generate_clip().
    """
    i0 = max(0, int(np.ceil(onset * fs)))
    i1 = min(len(buf), int(np.ceil((onset + support_mult * Td) * fs)))
    if i1 <= i0:
        return
    tr = np.arange(i0, i1) / fs - onset
    A = iwc_envelope(tr, pm, E, b)
    buf[i0:i1] += A * np.sin(2 * np.pi * f * (tr + 0.5 * chirp * tr ** 2 / Td) + phase)
    if env2_buf is not None and bb_ratio > 0:
        env2_buf[i0:i1] += (bb_ratio * A / np.sqrt(2)) ** 2


def generate_bowel_sound(fs, duration, fiwc, Td, PI, CIT, peak_frac=3.5 / 24,
                         noise_std=0.0, seed=None, normalize=True):
    """Eq. (6): sum of N IWCs at onsets from Eq. (5), plus Gaussian noise.

    fiwc, Td, peak_frac may be scalars or length-N arrays. (E, b) for each
    IWC come from calibrate_envelope(peak_frac*Td, Td).
    """
    PI = np.asarray(PI, float)
    CIT = np.asarray(CIT, float)
    N = len(PI)
    if len(CIT) != N:
        raise ValueError("PI and CIT must have the same length (= CQ).")
    f = np.broadcast_to(np.asarray(fiwc, float), (N,))
    Tds = np.broadcast_to(np.asarray(Td, float), (N,))
    pf = np.broadcast_to(np.asarray(peak_frac, float), (N,))

    t = np.arange(int(round(duration * fs))) / fs
    x = np.zeros_like(t)
    for ti, fi, Ti, pfi, pmi in zip(onsets_from_cit(CIT), f, Tds, pf, PI):
        E, b = calibrate_envelope(pfi * Ti, Ti)
        _render_iwc(x, fs, ti, Ti, fi, pmi, E, b)
    if noise_std > 0:
        x += np.random.default_rng(seed).normal(0, noise_std, x.shape)
    if normalize and np.max(np.abs(x)) > 0:
        x /= np.max(np.abs(x))
    return t, x


def generate_bs_at_cit_ratio(cit_ratio, fs=44100, N=20, Td=0.020, seed=None):
    """Sec. 3.2 recipe used for Fig. 3: N=20, Td=20 ms,
    pm_i = 0.96^i (sigma+0.5), T_i = r * Td * (1 + 2(sigma-0.5)).
    Envelope calibrated to the Fig. 1(f) timing instead of E=1, b=5."""
    rng = np.random.default_rng(seed)
    sigma = rng.uniform(0, 1, N)
    PI = 0.96 ** np.arange(1, N + 1) * (sigma + 0.5)
    CIT = np.clip(cit_ratio * Td * (1 + 2 * (sigma - 0.5)), 1e-4, None)
    duration = onsets_from_cit(CIT)[-1] + 3 * Td
    return generate_bowel_sound(fs, duration, 400.0, Td, PI, CIT, seed=seed)


# =====================================================================
# Part B: dataset clip generator
# =====================================================================
@dataclass
class SynthConfig:
    fs: int = 44100
    clip_len: float = 2.0            # every clip has exactly this length (s)
    margin: float = 0.05             # minimum silence at each clip edge (s)
    peak: float = 0.9                # clean clip peak-normalised to this

    # IWC (shared by ALL classes)
    f0_range: tuple = (270.0, 700.0)        # Table 1 spectral centroids ~270-750 Hz
    td_range: tuple = (0.018, 0.058)        # IWC duration; = Table 1 SB duration
    peak_frac_range: tuple = (0.12, 0.35)   # Fig. 1(f) ~0.15 .. Fig. 4 ~0.34
    f_jitter: float = 0.015                 # per-IWC relative frequency std
    drift_range: tuple = (-0.05, 0.05)      # slow f drift across an event
    chirp_range: tuple = (-0.03, 0.03)      # f change within one IWC
    # Paper's Eq. 6: every IWC starts at phase 0 at its own onset (the wall is
    # excited from rest by each contraction). Keep False: random phases make a
    # regular IWC train incoherent and destroy the harmonic bands of HS.
    random_phase: bool = False

    # Extension (not in the paper): envelope-shaped band-limited noise added
    # to each IWC, as amplitude ratio to the tonal part. Pure sines give a
    # far lower spectral flatness than Table 1 reports for real BS.
    # Set to (0, 0) for the paper-pure model.
    broadband_range: tuple = (0.0, 0.2)

    # CIT
    # CIT jitter j: T = r*Td*(1 + 2*j*(sigma-0.5)); the paper's Fig. 3 uses j=1.
    # HS is a near-PERIODIC IWC train: its harmonic bands sit at k / CIT
    # (k = 1, 2, ...), like voice pitch = glottal pulse rate, with fiwc acting
    # as the resonance that selects which harmonics are strong. That needs a
    # regular CIT, so HS gets low jitter; this regularity is what defines the
    # type, not an artefact. Other classes share one range.
    cit_jitter_range: tuple = (0.05, 0.5)
    hs_cit_jitter_range: tuple = (0.005, 0.04)
    hs_ratio_min: float = 0.03       # r -> 0 would need infinitely many IWCs
    max_cit: float = 0.100           # MB/SB separation criterion (Sec. 3.2)
    min_cit: float = 0.0005
    min_iwc: dict = None             # minimum IWC count per class

    def __post_init__(self):
        if self.min_iwc is None:
            self.min_iwc = {"SB": 1, "MB": 2, "CRS": 3, "HS": 3}


def ratio_to_class(r, Td, max_cit=0.100):
    """Class implied by a CIT ratio (Table 1 boundaries)."""
    if r < 0.2:
        return "HS"
    if r < 0.8:
        return "CRS"
    if r <= min(5.0, max_cit / Td):
        return "MB"
    return "SB"


def _amp_profile(u, rng):
    """Slow pressure (PI) trend across an event, u in [0, 1].
    Same family for every class. 'decay' generalises the paper's 0.96^i."""
    kind = rng.choice(["decay", "risefall", "flat"])
    if kind == "decay":
        return rng.uniform(0.2, 0.7) ** u, kind
    if kind == "risefall":
        p = rng.uniform(0.2, 0.8)
        return np.where(u < p, 0.3 + 0.7 * u / p, 0.3 + 0.7 * (1 - u) / (1 - p)), kind
    return np.ones_like(u), kind


def generate_clip(cls=None, cit_ratio=None, cfg=None, seed=None):
    """Generate one fixed-length CLEAN clip.

    cls       : "SB", "MB", "CRS", "HS"; CIT ratio sampled from its range.
    cit_ratio : instead of cls, give a CIT ratio directly (e.g. a continuous
                sweep including the transitional sounds the paper describes);
                the label is then derived with ratio_to_class().
    Returns (x, meta). x has exactly round(cfg.clip_len * cfg.fs) samples.
    """
    cfg = cfg or SynthConfig()
    rng = np.random.default_rng(seed)
    fs, n = cfg.fs, int(round(cfg.clip_len * cfg.fs))

    # --- shared IWC parameters ---------------------------------------
    Td = rng.uniform(*cfg.td_range)
    peak_frac = rng.uniform(*cfg.peak_frac_range)
    E, b = calibrate_envelope(peak_frac * Td, Td)
    f0 = rng.uniform(*cfg.f0_range)
    bb = rng.uniform(*cfg.broadband_range)

    # --- class / CIT ratio -------------------------------------------
    if cls is None and cit_ratio is None:
        cls = rng.choice(CLASSES)
    if cls is None:
        cls = ratio_to_class(cit_ratio, Td, cfg.max_cit)
    if cls not in CLASSES:
        raise ValueError(f"cls must be one of {CLASSES}")

    max_event = cfg.clip_len - 2 * cfg.margin - Td
    if cls == "SB":
        r = np.nan
        jit = np.nan
        cits = np.array([])
    else:
        if cit_ratio is None:
            lo, hi = TABLE1[cls]["cit_ratio"]
            if cls == "HS":
                lo = cfg.hs_ratio_min
            if cls == "MB":
                hi = min(hi, cfg.max_cit / Td)
            r = rng.uniform(lo, hi)
        else:
            r = float(cit_ratio)
        d_lo, d_hi = TABLE1[cls]["duration"]
        target = min(rng.uniform(d_lo, d_hi), max_event)
        jit = rng.uniform(*(cfg.hs_cit_jitter_range if cls == "HS"
                            else cfg.cit_jitter_range))
        cits = []
        t_last = 0.0
        while True:
            T = r * Td * (1 + 2 * jit * (rng.uniform() - 0.5))
            T = float(np.clip(T, cfg.min_cit, cfg.max_cit if cls == "MB" else np.inf))
            enough = len(cits) + 1 >= cfg.min_iwc[cls]
            if (t_last + T + Td > target and enough) or t_last + T + Td > max_event:
                break
            cits.append(T)
            t_last += T
        cits = np.array(cits)

    rel_onsets = np.concatenate([[0.0], np.cumsum(cits)])   # Eq. (5)
    N = len(rel_onsets)
    event_dur = rel_onsets[-1] + Td

    # --- per-IWC parameters --------------------------------------------
    u = rel_onsets / rel_onsets[-1] if N > 1 else np.zeros(1)
    profile, profile_kind = _amp_profile(u, rng)
    pms = profile * (rng.uniform(0, 1, N) + 0.5)               # PI, paper-style
    drift = rng.uniform(*cfg.drift_range)
    freqs = f0 * (1 + drift * u) * (1 + cfg.f_jitter * rng.standard_normal(N))
    chirps = rng.uniform(*cfg.chirp_range, N)
    phases = rng.uniform(0, 2 * np.pi, N) if cfg.random_phase else np.zeros(N)

    # --- place event in the fixed-length clip --------------------------
    latest = cfg.clip_len - cfg.margin - event_dur
    event_onset = rng.uniform(cfg.margin, max(cfg.margin, latest))

    x = np.zeros(n)
    env2 = np.zeros(n) if bb > 0 else None
    for i in range(N):
        _render_iwc(x, fs, event_onset + rel_onsets[i], Td, freqs[i], pms[i],
                    E, b, chirps[i], phases[i], env2, bb)

    if bb > 0:  # band-limited noise, energies of overlapping IWCs add incoherently
        sos = butter(4, [max(100.0, 0.5 * f0), min(0.45 * fs, 3.0 * f0)],
                     btype="band", fs=fs, output="sos")
        track = sosfilt(sos, rng.standard_normal(n))
        x += track / track.std() * np.sqrt(env2)

    scale = cfg.peak / np.max(np.abs(x))
    x *= scale

    meta = {
        "model_version": MODEL_VERSION,
        "label": cls,
        "fs": fs,
        "clip_len": cfg.clip_len,
        "event_onset": event_onset,
        "event_offset": event_onset + event_dur,
        "event_duration": event_dur,
        "n_iwc": N,
        "cit_ratio_target": r,
        "cit_ratio_actual": float(np.mean(cits) / Td) if len(cits) else np.nan,
        "cit_jitter": jit,
        "pulse_rate": float(1 / np.mean(cits)) if len(cits) else np.nan,  # HS pitch
        "f0": f0,
        "freq_drift": drift,
        "Td": Td,
        "peak_frac": peak_frac,
        "E": E,
        "b": b,
        "broadband_ratio": bb,
        "amp_profile": str(profile_kind),
        "scale": scale,
        "seed": seed,
        "config": asdict(cfg),   # full settings, for reproducibility
        # per-IWC arrays (keep out of a CSV; save as JSON/npz if needed)
        "iwc_onsets": event_onset + rel_onsets,
        "iwc_pm": pms * scale,
        "iwc_freq": freqs,
    }
    return x, meta
