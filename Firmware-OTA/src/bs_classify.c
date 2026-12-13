/*
 * Bowel-sound detection and classification from signal features (no ML).
 * Streaming port of classify_bs.py; see bs_classify.h for the method and
 * the few places where it has to differ from the script.
 *
 * Everything is static (no heap). RAM: about 40 KB, most of it the FFT
 * buffers (16 KB) and the recent body signal (8 KB).
 * CPU on the nRF52840 (64 MHz, FPU): filters and levels ~3 %, plus FFTs
 * only while a pulse longer than 32 ms is going on (~10 %).
 */

#include <math.h>
#include <string.h>

#include "bs_classify.h"

#if defined(__ZEPHYR__)
#include <arm_math.h>           /* CMSIS-DSP real FFT */
#define BS_CMSIS 1
#endif

#define HOP            BS_FRAME_HOP
#define FPS            BS_FPS
#define WIN            (2 * HOP)          /* 5 ms level window */

#define NFFT           2048               /* 7.8125 Hz bins */
#define BIN_HZ         ((float)BS_SAMPLE_RATE / NFFT)
#define NKEEP          256                /* bins kept: 0-2 kHz is enough */
#define XRING          2048               /* recent body samples (power of 2) */
#define RESP_SEG       2048               /* average-spectrum segment */

#define GROUP_FRAMES   40                 /* pulses < 100 ms apart: one event */
#define BRIDGE_FRAMES  4                  /* dips < 10 ms are bridged */
#define CLICK_PAD      8                  /* +-20 ms around a click event */
#define FRING          256                /* per-frame history (power of 2) */
#define LAG            3                  /* detection runs 3 frames behind */

#define SHORT_PULSE_SAMPLES   4000        /* < 0.25 s: 512-sample segments */
#define SHORT_HARM_SAMPLES    1600        /* < 0.1 s: harmonic test +2 dB */

#define K_BURST 1
#define K_HARM  2
#define K_CONT  4

/* ---- Band-pass filters ----------------------------------------------------
 * scipy.signal.butter(4, band, "bandpass", fs=16000, output="sos"), rows
 * b0 b1 b2 a1 a2. Each runs twice (8 sections): the same magnitude as the
 * script's filtfilt.
 */
static const float body_sos[4][5] = {
    { 3.0512214779e-03f, 6.1024429557e-03f, 3.0512214779e-03f, -1.1910269886e+00f, 3.7770852598e-01f },
    { 1.0000000000e+00f, 2.0000000000e+00f, 1.0000000000e+00f, -1.4089753879e+00f, 6.8509459247e-01f },
    { 1.0000000000e+00f, -2.0000000000e+00f, 1.0000000000e+00f, -1.9217635015e+00f, 9.2364113137e-01f },
    { 1.0000000000e+00f, -2.0000000000e+00f, 1.0000000000e+00f, -1.9716312725e+00f, 9.7319987123e-01f },
};

static const float click_sos[4][5] = {
    { 1.9050441083e-01f, 3.8100882166e-01f, 1.9050441083e-01f, 7.3483412760e-01f, 1.8014607011e-01f },
    { 1.0000000000e+00f, -2.0000000000e+00f, 1.0000000000e+00f, -1.2921429656e+00f, 4.3858061134e-01f },
    { 1.0000000000e+00f, 2.0000000000e+00f, 1.0000000000e+00f, 1.1291373113e+00f, 6.1810995026e-01f },
    { 1.0000000000e+00f, -2.0000000000e+00f, 1.0000000000e+00f, -1.6328842553e+00f, 7.7266552637e-01f },
};

struct biquad {
    float b0, b1, b2, a1, a2, z1, z2;
};

struct bandpass {
    struct biquad s[8];
};

static void bp_init(struct bandpass *f, const float sos[4][5])
{
    for (int i = 0; i < 8; i++) {
        const float *c = sos[i % 4];

        f->s[i] = (struct biquad){ c[0], c[1], c[2], c[3], c[4], 0.0f, 0.0f };
    }
}

static inline float bp_run(struct bandpass *f, float x)
{
    for (int i = 0; i < 8; i++) {
        struct biquad *q = &f->s[i];
        float y = q->b0 * x + q->z1;

        q->z1 = q->b1 * x - q->a1 * y + q->z2;
        q->z2 = q->b2 * x - q->a2 * y;
        x = y;
    }
    return x;
}

/* ---- Running percentile ----------------------------------------------------
 * The script's running_pct(): the level every `step` frames, percentile of
 * the last `size` of those. Here over the PAST window only, kept in a
 * histogram of 0.25 dB bins (no sorting).
 */
#define RP_MIN_DB   (-160.0f)
#define RP_STEP_DB  0.25f
#define RP_NBINS    720                   /* -160 .. +20 dB */
#define RP_MAXN     501

struct runpct {
    float pct;
    uint16_t step;
    uint16_t size;
    uint16_t count;
    uint16_t head;
    float value;
    uint16_t ring[RP_MAXN];
    uint16_t hist[RP_NBINS];
};

static void rp_init(struct runpct *r, float pct, float seconds)
{
    int step = (int)lroundf(seconds * FPS / 500.0f);
    int size;

    memset(r, 0, sizeof(*r));
    if (step < 4) {
        step = 4;
    }
    size = ((int)(seconds * FPS / step)) | 1;
    if (size > RP_MAXN) {
        size = RP_MAXN;
    }
    r->pct = pct;
    r->step = (uint16_t)step;
    r->size = (uint16_t)size;
    r->value = NAN;
}

static void rp_push(struct runpct *r, float db)
{
    int b = (int)floorf((db - RP_MIN_DB) / RP_STEP_DB);

    if (b < 0) {
        b = 0;
    } else if (b >= RP_NBINS) {
        b = RP_NBINS - 1;
    }
    if (r->count == r->size) {
        r->hist[r->ring[r->head]]--;      /* drop the oldest */
    } else {
        r->count++;
    }
    r->ring[r->head] = (uint16_t)b;
    r->hist[b]++;
    r->head = (uint16_t)((r->head + 1) % r->size);

    /* scipy's rank: int(size * percentile / 100), size - 1 for 100 % */
    int rank = (r->pct >= 100.0f) ? r->count - 1 : (int)((float)r->count * r->pct / 100.0f);
    int acc = 0;

    if (rank >= r->count) {
        rank = r->count - 1;
    }
    for (b = 0; b < RP_NBINS; b++) {
        acc += r->hist[b];
        if (acc > rank) {
            break;
        }
    }
    r->value = RP_MIN_DB + ((float)b + 0.5f) * RP_STEP_DB;
}

/* ---- FFT --------------------------------------------------------------------
 * fft_power_acc(): acc[k] += |FFT(buf)[k]|^2 for k < NKEEP. buf (NFFT
 * floats) may be overwritten.
 */
#if BS_CMSIS
static arm_rfft_fast_instance_f32 rfft;
static float fft_out[NFFT];

static void fft_setup(void)
{
    /* the size-specific init links only the 2048-point tables (~20 KB of
     * flash) instead of the tables for every size */
    arm_rfft_fast_init_2048_f32(&rfft);
}

static void fft_power_acc(float *buf, float *acc)
{
    arm_rfft_fast_f32(&rfft, buf, fft_out, 0);
    /* packed: [0] = DC, [1] = Nyquist, then re/im pairs from bin 1 */
    acc[0] += fft_out[0] * fft_out[0];
    for (int k = 1; k < NKEEP; k++) {
        acc[k] += fft_out[2 * k] * fft_out[2 * k] + fft_out[2 * k + 1] * fft_out[2 * k + 1];
    }
}
#else
/* Plain radix-2 FFT for the PC test program (speed doesn't matter there). */
static float fft_re[NFFT], fft_im[NFFT];

static void fft_setup(void)
{
}

static void fft_power_acc(float *buf, float *acc)
{
    const double pi = 3.14159265358979323846;

    for (int i = 1, j = 0; i < NFFT; i++) {          /* bit reversal */
        int bit = NFFT >> 1;

        for (; j & bit; bit >>= 1) {
            j ^= bit;
        }
        j ^= bit;
        if (i < j) {
            float t = buf[i];

            buf[i] = buf[j];
            buf[j] = t;
        }
    }
    for (int i = 0; i < NFFT; i++) {
        fft_re[i] = buf[i];
        fft_im[i] = 0.0f;
    }
    for (int len = 2; len <= NFFT; len <<= 1) {
        double ang = -2.0 * pi / len;

        for (int i = 0; i < NFFT; i += len) {
            for (int k = 0; k < len / 2; k++) {
                double wr = cos(ang * k), wi = sin(ang * k);
                double ur = fft_re[i + k], ui = fft_im[i + k];
                double xr = fft_re[i + k + len / 2], xi = fft_im[i + k + len / 2];
                double vr = xr * wr - xi * wi, vi = xr * wi + xi * wr;

                fft_re[i + k] = (float)(ur + vr);
                fft_im[i + k] = (float)(ui + vi);
                fft_re[i + k + len / 2] = (float)(ur - vr);
                fft_im[i + k + len / 2] = (float)(ui - vi);
            }
        }
    }
    for (int k = 0; k < NKEEP; k++) {
        acc[k] += fft_re[k] * fft_re[k] + fft_im[k] * fft_im[k];
    }
}
#endif

/* ---- State ------------------------------------------------------------------ */

enum { RUN_IDLE, RUN_ACTIVE, RUN_GAP };

static struct {
    struct bs_params p;
    bs_event_cb cb;
    void *user;
    uint32_t skip_frames;

    struct bandpass f_body, f_amb, f_hi;

    /* levels: energy of the current and the previous 40-sample block */
    uint16_t hop_n;
    float e_body, e_amb, e_hi;
    float pe_body, pe_amb, pe_hi;
    uint32_t frames;                      /* frames computed so far */
    uint32_t nsamp;                       /* samples seen so far */

    struct runpct bg, amb_med, hi_med;
    float lvl[FRING], thr[FRING], amb_d[FRING], hi_d[FRING], click[FRING];

    /* current run (candidate pulse) */
    int run_state;
    uint32_t run_s, gap_s;
    uint8_t gap_len;
    bool run_reached;
    float run_peak, gap_peak;
    uint32_t run_amb0, gap_amb;
    uint32_t amb_cum;                     /* frames with a loud ambient mic */

    /* spectrum of the current run (Welch: 50 % overlap, Hann) */
    uint32_t seg_next[2];                 /* next segment start, sample */
    uint16_t seg_n[2];
    float seg_acc[2][NKEEP];              /* [0]: 512 samples, [1]: 1024 */

    /* current event */
    bool ev_open;
    uint32_t ev_s, ev_e;
    uint16_t ev_n;
    uint8_t ev_kinds;
    float ev_f0, ev_best, ev_peak, since_peak;
    uint32_t ev_amb0, ev_amb_e;
    float ev_click;
    int64_t ev_click_next;
    bool ev_click_ok;

    /* average spectrum of the recording so far */
    float resp_acc[NKEEP];
    uint32_t resp_n;

    float xring[XRING];                   /* band-passed body signal */
    float fft_buf[NFFT];
    float hann_half[NFFT / 2 + 1];        /* periodic Hann, first half */
} st;

static const int seg_len[2] = { 512, 1024 };

void bs_default_params(struct bs_params *p)
{
    *p = (struct bs_params){
        .bg_window_s = 5.0f,
        .bg_pct = 20.0f,
        .bg_margin_db = 10.0f,
        .bg_floor_db = NAN,
        .ambient_db = 10.0f,
        .click_db = 9.0f,
        .sb_max_s = 0.06f,
        .min_pulse_s = 0.008f,
        .harmonic_db = 6.0f,
        .max_dur_s = 6.0f,
        .skip_start_s = 1.0f,
        .use_ambient = true,
    };
}

const char *bs_type_name(uint8_t type)
{
    static const char *const names[BS_TYPE_COUNT] = { "SB", "MB", "CRS", "HS", "CS", "UNC" };

    return type < BS_TYPE_COUNT ? names[type] : "-";
}

const char *bs_reject_name(uint8_t reject)
{
    static const char *const names[] = { "", "ambient", "click", "too long" };

    return reject <= BS_REJ_TOO_LONG ? names[reject] : "?";
}

void bs_reset(const struct bs_params *p, bs_event_cb cb, void *user)
{
    memset(&st, 0, sizeof(st));
    if (p) {
        st.p = *p;
    } else {
        bs_default_params(&st.p);
    }
    st.cb = cb;
    st.user = user;
    st.skip_frames = (uint32_t)(st.p.skip_start_s * FPS);

    bp_init(&st.f_body, body_sos);
    bp_init(&st.f_amb, body_sos);
    bp_init(&st.f_hi, click_sos);
    rp_init(&st.bg, st.p.bg_pct, st.p.bg_window_s);
    rp_init(&st.amb_med, 50.0f, 5.0f);
    rp_init(&st.hi_med, 50.0f, 5.0f);

    for (int n = 0; n <= NFFT / 2; n++) {
        st.hann_half[n] = 0.5f - 0.5f * cosf(2.0f * 3.14159265f * (float)n / NFFT);
    }
    fft_setup();
    st.run_state = RUN_IDLE;
}

/* ---- Spectra ---------------------------------------------------------------- */

/* Adds the power spectrum of samples [start, start + len) to acc: mean
 * removed, Hann window, zero-padded to NFFT (scipy.signal.welch). */
static void seg_power(uint32_t start, int len, float *acc)
{
    float mean = 0.0f;
    int stride = NFFT / len;

    for (int n = 0; n < len; n++) {
        float v = st.xring[(start + (uint32_t)n) & (XRING - 1)];

        st.fft_buf[n] = v;
        mean += v;
    }
    mean /= (float)len;
    for (int n = 0; n < len; n++) {
        int i = n * stride;

        if (i > NFFT / 2) {
            i = NFFT - i;
        }
        st.fft_buf[n] = (st.fft_buf[n] - mean) * st.hann_half[i];
    }
    memset(&st.fft_buf[len], 0, sizeof(float) * (size_t)(NFFT - len));
    fft_power_acc(st.fft_buf, acc);
}

/* Welch segments of the current run that end by sample `upto`. */
static void run_segments(uint32_t upto)
{
    uint32_t run_start = st.run_s * HOP;
    uint32_t run_len = upto - run_start;

    /* a pulse longer than max_dur makes the event too long: no test */
    if ((float)run_len > st.p.max_dur_s * BS_SAMPLE_RATE) {
        return;
    }
    for (int k = 0; k < 2; k++) {
        int len = seg_len[k];

        /* 512-sample segments only matter for pulses under 0.25 s */
        if (k == 0 && run_len >= SHORT_PULSE_SAMPLES) {
            continue;
        }
        while (st.seg_next[k] + (uint32_t)len <= upto) {
            if (st.nsamp - st.seg_next[k] > XRING) {
                st.seg_next[k] += (uint32_t)len / 2;   /* too old: skip */
                continue;
            }
            seg_power(st.seg_next[k], len, st.seg_acc[k]);
            st.seg_n[k]++;
            st.seg_next[k] += (uint32_t)len / 2;
        }
    }
}

static void response_update(void)
{
    seg_power(st.nsamp - RESP_SEG, RESP_SEG, st.resp_acc);
    st.resp_n++;
}

/* ---- Harmonic test (the script's harmonic()) ------------------------------- */

static float sdb[NKEEP];

static float sdb_at(float f)
{
    float x = f / BIN_HZ;
    int k = (int)x;
    float t = x - (float)k;

    if (k < 0) {
        return sdb[0];
    }
    if (k >= NKEEP - 1) {
        return sdb[NKEEP - 1];
    }
    return sdb[k] * (1.0f - t) + sdb[k + 1] * t;
}

/* The script looks +-2 bins of 1.95 Hz around each frequency. */
#define FINE_HZ (16000.0f / 8192.0f)

static float peak_at(float f)
{
    float m = -INFINITY;

    for (int d = -2; d <= 2; d++) {
        float v = sdb_at(f + (float)d * FINE_HZ);

        if (v > m) {
            m = v;
        }
    }
    return m;
}

static float trough_at(float f)
{
    float s = 0.0f;

    for (int d = -2; d <= 2; d++) {
        s += sdb_at(f + (float)d * FINE_HZ);
    }
    return s / 5.0f;
}

/* Returns true if harmonic; *f0 and *score as the script. */
static bool harmonic(const float *acc, uint16_t nseg, uint32_t len_samples, float *f0, float *score)
{
    float min_db = st.p.harmonic_db;
    float best = -INFINITY;
    int best_i = -1;

    for (int k = 0; k < NKEEP; k++) {
        float p = acc[k] / (float)(nseg ? nseg : 1);
        float r = st.resp_n ? st.resp_acc[k] / (float)st.resp_n : 1.0f;

        sdb[k] = 10.0f * log10f(p + 1e-20f) - 10.0f * log10f(r + 1e-20f);
    }

    for (int i = 0; i < 126; i++) {                     /* f0 150..400 Hz */
        float f = 150.0f + 2.0f * (float)i;
        float sum = 0.0f;
        int valid = 0, strong = 0;

        for (int h = 1; h <= 6; h++) {
            float hf = f * (float)h, lo = hf - f / 2.0f, hi = hf + f / 2.0f;

            if (lo < 80.0f || hi > 1500.0f) {
                continue;
            }
            float c = peak_at(hf) - (trough_at(lo) + trough_at(hi)) / 2.0f;

            sum += c;
            valid++;
            if (c >= min_db / 2.0f) {
                strong++;
            }
        }
        float s = (strong >= 3) ? sum / (float)valid : -INFINITY;

        if (s > best) {
            best = s;
            best_i = i;
        }
    }
    if (best_i < 0) {
        best_i = 0;
    }
    if (len_samples < SHORT_HARM_SAMPLES) {
        min_db += 2.0f;
    }
    *f0 = 150.0f + 2.0f * (float)best_i;
    *score = best;
    return best >= min_db;
}

/* ---- Events ------------------------------------------------------------------ */

static void click_catch_up(int64_t latest)
{
    while (st.ev_click_ok && st.ev_click_next <= latest &&
           st.ev_click_next < (int64_t)st.ev_e + CLICK_PAD) {
        if (latest - st.ev_click_next >= FRING - 8) {
            st.ev_click_ok = false;       /* long event: no click test */
            break;
        }
        float v = st.click[st.ev_click_next & (FRING - 1)];

        if (v > st.ev_click) {
            st.ev_click = v;
        }
        st.ev_click_next++;
    }
}

static void event_finish(void)
{
    struct bs_event ev = { 0 };
    uint32_t frames = st.ev_e - st.ev_s;
    float dur = (float)frames / FPS;
    float amb_frac = frames ? (float)(st.ev_amb_e - st.ev_amb0) / (float)frames : 0.0f;
    bool click = st.p.use_ambient && !isnan(st.p.click_db) && dur <= 0.1f && st.ev_click_ok &&
                 st.ev_click >= st.p.click_db;

    ev.start_ms = (uint32_t)((uint64_t)st.ev_s * 1000U / FPS);
    ev.duration_ms = (uint32_t)((uint64_t)frames * 1000U / FPS);
    ev.n_pulses = st.ev_n;
    ev.peak_db = st.ev_peak;
    ev.ambient_frac = amb_frac;
    ev.reject = amb_frac >= 0.3f ? BS_REJ_AMBIENT
              : click ? BS_REJ_CLICK
              : dur > st.p.max_dur_s ? BS_REJ_TOO_LONG
              : BS_KEPT;

    if (ev.reject != BS_KEPT) {
        ev.type = BS_TYPE_NONE;
        ev.f0_hz = NAN;
        ev.harmonic_db = NAN;
    } else {
        uint8_t k = st.ev_kinds;

        ev.type = k == K_BURST ? (st.ev_n == 1 ? BS_TYPE_SB : BS_TYPE_MB)
                : k == K_HARM ? BS_TYPE_HS
                : k == K_CONT ? (dur >= 0.2f ? BS_TYPE_CRS : BS_TYPE_UNC)
                : BS_TYPE_CS;
        ev.f0_hz = st.ev_f0;
        ev.harmonic_db = st.ev_best;
    }
    st.ev_open = false;
    if (st.cb) {
        st.cb(&ev, st.user);
    }
}

/* A run ended at frame e (exclusive). amb_e: loud-ambient count before e. */
static void run_end(uint32_t e, uint32_t amb_e, int64_t latest_click)
{
    uint32_t s = st.run_s;
    float dur = (float)(e - s) / FPS;

    if (!st.run_reached || s < st.skip_frames || dur < st.p.min_pulse_s) {
        return;                           /* not a pulse */
    }

    /* kind of pulse */
    uint8_t kind;
    float f0 = NAN, score = NAN;

    if (dur <= st.p.sb_max_s) {
        kind = K_BURST;
    } else if (dur > st.p.max_dur_s) {
        kind = K_CONT;                    /* event is too long anyway */
    } else {
        uint32_t len = (e - s) * HOP;
        int k = len < SHORT_PULSE_SAMPLES ? 0 : 1;

        kind = harmonic(st.seg_acc[k], st.seg_n[k], len, &f0, &score) ? K_HARM : K_CONT;
    }

    if (st.ev_open && s < st.ev_e + GROUP_FRAMES) {
        /* within 100 ms of the event's last pulse: same event */
        st.ev_e = e;
        st.ev_n = st.ev_n < UINT16_MAX ? st.ev_n + 1 : st.ev_n;
        st.ev_amb_e = amb_e;
        st.ev_peak = fmaxf(st.ev_peak, fmaxf(st.since_peak, st.run_peak));
    } else {
        if (st.ev_open) {
            event_finish();
        }
        st.ev_open = true;
        st.ev_s = s;
        st.ev_e = e;
        st.ev_n = 1;
        st.ev_kinds = 0;
        st.ev_f0 = NAN;
        st.ev_best = NAN;
        st.ev_amb0 = st.run_amb0;
        st.ev_amb_e = amb_e;
        st.ev_peak = st.run_peak;
        st.ev_click = -INFINITY;
        st.ev_click_next = (int64_t)s - CLICK_PAD < 0 ? 0 : (int64_t)s - CLICK_PAD;
        st.ev_click_ok = true;
    }
    st.since_peak = -INFINITY;
    click_catch_up(latest_click);

    /* f0 / score as the script: the last harmonic pulse, else the first
     * non-harmonic long pulse */
    st.ev_kinds |= kind;
    if (kind == K_HARM) {
        st.ev_f0 = f0;
        st.ev_best = score;
    } else if (kind == K_CONT && isnan(st.ev_best)) {
        st.ev_best = score;
    }
}

static void run_start(uint32_t f, bool reach, float lvl)
{
    st.run_state = RUN_ACTIVE;
    st.run_s = f;
    st.run_reached = reach;
    st.run_peak = lvl;
    st.run_amb0 = st.amb_cum;
    for (int k = 0; k < 2; k++) {
        st.seg_next[k] = f * HOP;
        st.seg_n[k] = 0;
        memset(st.seg_acc[k], 0, sizeof(st.seg_acc[k]));
    }
}

/* One detection frame f (LAG frames behind the newest). */
static void detect(uint32_t f, float amb_rise, int64_t latest_click)
{
    float lvl = st.lvl[f & (FRING - 1)];
    float thr = st.thr[f & (FRING - 1)];
    bool above = lvl >= thr - 6.0f;
    bool reach = lvl >= thr;

    switch (st.run_state) {
    case RUN_IDLE:
        if (above) {
            run_start(f, reach, lvl);
            run_segments((f + 1) * HOP);
        }
        break;
    case RUN_ACTIVE:
        if (above) {
            st.run_reached |= reach;
            st.run_peak = fmaxf(st.run_peak, lvl);
            run_segments((f + 1) * HOP);
        } else {
            st.run_state = RUN_GAP;
            st.gap_s = f;
            st.gap_len = 1;
            st.gap_peak = lvl;
            st.gap_amb = st.amb_cum;
        }
        break;
    case RUN_GAP:
        if (above) {
            /* dip shorter than 10 ms: bridged */
            st.run_state = RUN_ACTIVE;
            st.run_reached |= reach;
            st.run_peak = fmaxf(st.run_peak, fmaxf(st.gap_peak, lvl));
            run_segments((f + 1) * HOP);
        } else if (++st.gap_len >= BRIDGE_FRAMES) {
            st.run_state = RUN_IDLE;
            run_end(st.gap_s, st.gap_amb, latest_click);
        } else {
            st.gap_peak = fmaxf(st.gap_peak, lvl);
        }
        break;
    }

    if (amb_rise >= st.p.ambient_db) {
        st.amb_cum++;
    }
    if (st.ev_open) {
        st.since_peak = fmaxf(st.since_peak, lvl);
        click_catch_up(latest_click);

        /* final once no pulse can join any more */
        if (f + 1 >= st.ev_e + GROUP_FRAMES &&
            (st.run_state == RUN_IDLE || st.run_s >= st.ev_e + GROUP_FRAMES)) {
            event_finish();
        }
    }
}

/* ---- Frames -------------------------------------------------------------------- */

static float ring_or_zero(const float *ring, int64_t i)
{
    return i < 0 ? 0.0f : ring[i & (FRING - 1)];
}

/* Detection for frame f = i - LAG once frame i exists (or is padding). */
static void after_frame(uint32_t i)
{
    /* click rise of frame i - 1: mean of hi_d[i-3 .. i] */
    if (i >= 1) {
        int64_t g = (int64_t)i - 1;
        float c = 0.0f;

        for (int64_t k = g - 2; k <= g + 1; k++) {
            c += ring_or_zero(st.hi_d, k);
        }
        st.click[g & (FRING - 1)] = c / 4.0f;
    }
    if (i >= LAG) {
        int64_t f = (int64_t)i - LAG;
        float a = 0.0f;

        /* ambient rise: mean of amb_d[f-4 .. f+3] */
        for (int64_t k = f - 4; k <= f + 3; k++) {
            a += ring_or_zero(st.amb_d, k);
        }
        detect((uint32_t)f, st.p.use_ambient ? a / 8.0f : -INFINITY, (int64_t)i - 1);
    }
}

static void frame_done(void)
{
    uint32_t i = st.frames;
    float lb = 10.0f * log10f((st.pe_body + st.e_body) / WIN + 1e-14f);
    float la = 10.0f * log10f((st.pe_amb + st.e_amb) / WIN + 1e-14f);
    float lh = 10.0f * log10f((st.pe_hi + st.e_hi) / WIN + 1e-14f);

    st.pe_body = st.e_body;
    st.pe_amb = st.e_amb;
    st.pe_hi = st.e_hi;
    st.e_body = st.e_amb = st.e_hi = 0.0f;

    if (i % st.bg.step == 0) {
        rp_push(&st.bg, lb);
    }
    if (i % st.amb_med.step == 0) {
        rp_push(&st.amb_med, la);
    }
    if (i % st.hi_med.step == 0) {
        rp_push(&st.hi_med, lh);
    }

    float thr = st.bg.value + st.p.bg_margin_db;

    if (!isnan(st.p.bg_floor_db) && thr < st.p.bg_floor_db) {
        thr = st.p.bg_floor_db;
    }
    st.lvl[i & (FRING - 1)] = lb;
    st.thr[i & (FRING - 1)] = thr;
    st.amb_d[i & (FRING - 1)] = la - st.amb_med.value;
    st.hi_d[i & (FRING - 1)] = lh - st.hi_med.value;
    st.frames++;
    after_frame(i);
}

void bs_process(const int16_t *lr, size_t frames)
{
    for (size_t n = 0; n < frames; n++) {
        float amb = (float)lr[2 * n] / 32768.0f;
        float body = (float)lr[2 * n + 1] / 32768.0f;
        float xb = bp_run(&st.f_body, body);
        float xa = bp_run(&st.f_amb, amb);
        float xh = bp_run(&st.f_hi, amb);

        st.xring[st.nsamp & (XRING - 1)] = xb;
        st.nsamp++;
        st.e_body += xb * xb;
        st.e_amb += xa * xa;
        st.e_hi += xh * xh;

        if ((st.nsamp & (RESP_SEG - 1)) == 0) {
            response_update();
        }
        if (++st.hop_n == HOP) {
            st.hop_n = 0;
            frame_done();
        }
    }
}

void bs_flush(void)
{
    uint32_t n = st.frames;

    /* the last LAG frames: what comes after the end counts as 0 (the
     * script's zero-padded smoothing) */
    for (uint32_t i = n; i < n + LAG; i++) {
        st.amb_d[i & (FRING - 1)] = 0.0f;
        st.hi_d[i & (FRING - 1)] = 0.0f;
        if (i >= LAG) {
            after_frame(i);
        }
    }

    /* a run still going ends with the recording; a dip at the very end
     * isn't bridged */
    int64_t latest = (int64_t)n + LAG - 2;          /* newest click value */

    if (st.run_state == RUN_ACTIVE) {
        st.run_state = RUN_IDLE;
        run_end(n, st.amb_cum, latest);
    } else if (st.run_state == RUN_GAP) {
        st.run_state = RUN_IDLE;
        run_end(st.gap_s, st.gap_amb, latest);
    }
    if (st.ev_open) {
        click_catch_up(latest);
        event_finish();
    }
}

/* ---- Message for the app and the owner lock ---------------------------------- */

static void put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
    put16(p, (uint16_t)v);
    put16(p + 2, (uint16_t)(v >> 16));
}

static uint8_t to_i8(float v)
{
    if (isnan(v) || v < -127.0f) {
        return (uint8_t)(int8_t)-128;     /* none / -inf */
    }
    return (uint8_t)(int8_t)(v > 127.0f ? 127 : (int)lroundf(v));
}

void bs_pack_event(uint8_t out[BS_MSG_LEN], const struct bs_event *ev, uint8_t session,
                   uint32_t seq, uint32_t analysed_ms, const uint16_t kept[BS_TYPE_COUNT])
{
    float amb = ev->ambient_frac < 0.0f ? 0.0f : (ev->ambient_frac > 1.0f ? 1.0f : ev->ambient_frac);

    memset(out, 0, BS_MSG_LEN);
    out[0] = BS_MSG_VERSION;
    out[1] = session;
    out[2] = ev->type;
    out[3] = ev->reject;
    put32(&out[4], seq);
    put32(&out[8], ev->start_ms);
    put16(&out[12], ev->duration_ms > 65535U ? 65535U : (uint16_t)ev->duration_ms);
    put16(&out[14], isnan(ev->f0_hz) ? 0 : (uint16_t)lroundf(ev->f0_hz));
    out[16] = to_i8(ev->harmonic_db);
    out[17] = to_i8(ev->peak_db);
    out[18] = (uint8_t)lroundf(amb * 100.0f);
    out[19] = ev->n_pulses > 255 ? 255 : (uint8_t)ev->n_pulses;
    put32(&out[20], analysed_ms);
    for (int t = 0; t < BS_TYPE_COUNT; t++) {
        put16(&out[24 + 2 * t], kept[t]);
    }
}

static int bs_owner;

bool bs_claim(int owner)
{
    int expected = 0;

    return __atomic_compare_exchange_n(&bs_owner, &expected, owner, false,
                                       __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
}

void bs_release(int owner)
{
    int expected = owner;

    (void)__atomic_compare_exchange_n(&bs_owner, &expected, 0, false,
                                      __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
}

int bs_owner_now(void)
{
    return __atomic_load_n(&bs_owner, __ATOMIC_SEQ_CST);
}
