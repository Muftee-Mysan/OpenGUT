#ifndef BS_CLASSIFY_H
#define BS_CLASSIFY_H

/*
 * From Lithira Budvin's Firmware-OTA (ota-app-control branch), unchanged:
 * a streaming C port of classify_bs.py (ML/Models/BS-Signal-Classifier).
 *
 * Bowel-sound (BS) detection and classification from signal features only
 * (no machine-learning model). A streaming port of classify_bs.py with
 * --model-thr -1, following Du et al., Sensors 2018, 18, 4240:
 *
 *   SB   single burst       one pulse <= 60 ms, nothing else within 100 ms
 *   MB   multiple bursts    several short pulses with silent gaps
 *   CRS  continuous random  long (>= 200 ms), not harmonic
 *   HS   harmonic sound     long pulse with harmonics of a 150-400 Hz f0
 *   CS   combination        a mix of the above in one event
 *   UNC  unclassified       long pulse(s), not harmonic, 60-200 ms
 *
 * Input: 16 kHz stereo, left = ambient microphone, right = body microphone.
 *
 * Steps (see classify_bs.py for the reasoning behind each number):
 *   1. band-pass 100-1500 Hz (body, ambient) and 1-6 kHz (ambient, clicks);
 *      the 4th-order Butterworth runs twice, which gives the same magnitude
 *      response as the script's zero-phase filtfilt
 *   2. level (dB) over 5 ms windows every 2.5 ms
 *   3. threshold: --bg-pct percentile of the last --bg-window s of level,
 *      + --bg-margin dB (the script's adaptive mode)
 *   4. pulses: runs above threshold - 6 dB that reach the threshold, dips
 *      under 10 ms bridged, pulses under 8 ms dropped; pulses < 100 ms
 *      apart form one event
 *   5. rejected: loud ambient microphone (outside sound), ambient clicks
 *      (typing, tapping), events longer than 6 s (movement)
 *   6. type from pulse lengths and gaps; long pulses get the harmonic test
 *      on their averaged spectrum divided by the recording's average one
 *
 * Differences from the script, because the board only sees the past:
 *   - the running background and the ambient medians use the last 5 s
 *     (the script centres the window: 2.5 s before and after)
 *   - the average spectrum used by the harmonic test is the average so
 *     far, not over the whole recording
 *   - FFT of 2048 points (7.8 Hz bins) instead of 8192 (2.0 Hz)
 *   - times are a few ms later (causal filters instead of zero-phase)
 * tools/bs_pc compares the results with the script on WAV files.
 */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define BS_SAMPLE_RATE  16000
#define BS_FRAME_HOP    40          /* 2.5 ms */
#define BS_FPS          (BS_SAMPLE_RATE / BS_FRAME_HOP)

enum bs_type {
    BS_TYPE_SB = 0,
    BS_TYPE_MB = 1,
    BS_TYPE_CRS = 2,
    BS_TYPE_HS = 3,
    BS_TYPE_CS = 4,
    BS_TYPE_UNC = 5,
    BS_TYPE_COUNT = 6,
    BS_TYPE_NONE = 0xFF,     /* rejected events */
};

enum bs_reject {
    BS_KEPT = 0,
    BS_REJ_AMBIENT = 1,      /* outside sound on the ambient microphone */
    BS_REJ_CLICK = 2,        /* typing / tapping click */
    BS_REJ_TOO_LONG = 3,     /* longer than max_dur_s: movement */
};

/* One event, reported when it has ended (100 ms after its last pulse). */
struct bs_event {
    uint32_t start_ms;       /* since bs_reset() */
    uint32_t duration_ms;
    uint16_t n_pulses;
    uint8_t type;            /* enum bs_type (BS_TYPE_NONE if rejected) */
    uint8_t reject;          /* enum bs_reject */
    float f0_hz;             /* fundamental of a harmonic pulse, else NAN */
    float harmonic_db;       /* harmonic test score (as the script), NAN if
                              * no long pulse, -INFINITY if no harmonics */
    float peak_db;           /* loudest 5 ms level in the event */
    float ambient_frac;      /* share of the event with a loud ambient mic */
};

/* Settings; names and defaults as classify_bs.py's options. */
struct bs_params {
    float bg_window_s;       /* 5     running background window */
    float bg_pct;            /* 20    percentile taken as background */
    float bg_margin_db;      /* 10    threshold above the background */
    float bg_floor_db;       /* NAN   never below this (NAN: no floor) */
    float ambient_db;        /* 10    ambient rise marking outside sound */
    float click_db;          /* 9     ambient click (NAN: off) */
    float sb_max_s;          /* 0.06  longest pulse counted as a burst */
    float min_pulse_s;       /* 0.008 shorter pulses are dropped */
    float harmonic_db;       /* 6     harmonic test threshold */
    float max_dur_s;         /* 6     longest event kept */
    float skip_start_s;      /* 1     ignored after start */
    bool use_ambient;        /* true  false: mono, no ambient rejection */
};

typedef void (*bs_event_cb)(const struct bs_event *ev, void *user);

/* Default settings (the script's defaults). */
void bs_default_params(struct bs_params *p);

/* Starts over (call when the microphones start). p may be NULL for the
 * defaults. cb gets every event, kept or rejected, from bs_process(). */
void bs_reset(const struct bs_params *p, bs_event_cb cb, void *user);

/* Feeds audio: frames of interleaved int16 [ambient, body]. */
void bs_process(const int16_t *lr, size_t frames);

/* End of the audio: reports the event still open, if any. */
void bs_flush(void);

/*
 * Event message for the app (Bluetooth), all little endian, BS_MSG_LEN bytes:
 *   [0]      u8  layout version (BS_MSG_VERSION)
 *   [1]      u8  session: +1 each time the mics start; 0 = file analysis
 *   [2]      u8  type: 0 SB, 1 MB, 2 CRS, 3 HS, 4 CS, 5 UNC, 0xFF rejected
 *   [3]      u8  rejected: 0 kept, 1 ambient sound, 2 click, 3 too long
 *   [4..7]   u32 event number in this session (kept and rejected)
 *   [8..11]  u32 start, ms (since the mics started / from the file start)
 *   [12..13] u16 duration, ms
 *   [14..15] u16 f0 of a harmonic sound, Hz (0 = none)
 *   [16]     i8  harmonic test score, dB (-128 = none)
 *   [17]     i8  loudest level, dB
 *   [18]     u8  share of the event with a loud ambient mic, %
 *   [19]     u8  number of pulses (up to 255)
 *   [20..23] u32 ms of audio analysed so far
 *   [24..35] u16 x 6 kept events of each type so far (SB..UNC)
 */
#define BS_MSG_VERSION  1
#define BS_MSG_LEN      36

void bs_pack_event(uint8_t out[BS_MSG_LEN], const struct bs_event *ev, uint8_t session,
                   uint32_t seq, uint32_t analysed_ms, const uint16_t kept[BS_TYPE_COUNT]);

/* There is one classifier: live listening (mics) and file analysis take
 * turns. bs_claim() returns false if the other one has it. */
enum { BS_OWNER_LIVE = 1, BS_OWNER_FILE = 2 };
bool bs_claim(int owner);
void bs_release(int owner);
int bs_owner_now(void);               /* 0 = free */

/* Short name: "SB", "MB", ... ("-" for BS_TYPE_NONE). */
const char *bs_type_name(uint8_t type);
const char *bs_reject_name(uint8_t reject);

#endif /* BS_CLASSIFY_H */
