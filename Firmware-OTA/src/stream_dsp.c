/* 4:1 stereo decimator for the live stream (see stream_dsp.h). */

#include <string.h>

#include "stream_dsp.h"

/* Q15 low-pass, cut-off 1.8 kHz at 16 kHz, sums to 32768 (unity at DC). */
static const int16_t coef[DECIM_TAPS] = {
    0, 3, 7, 9, 4, -10, -29, -40, -29, 11, 70, 115, 109, 27, -112, -246,
    -287, -169, 103, 425, 621, 522, 69, -616, -1226, -1370, -733, 763,
    2876, 5082, 6751, 7368, 6751, 5082, 2876, 763, -733, -1370, -1226,
    -616, 69, 522, 621, 425, 103, -169, -287, -246, -112, 27, 109, 115,
    70, 11, -29, -40, -29, -10, 4, 9, 7, 3, 0,
};

/* Longest block the main loop passes in (60 ms at 16 kHz). */
#define MAX_IN_FRAMES 960

static int16_t work[DECIM_TAPS - 1 + MAX_IN_FRAMES];

void decimator_reset(struct decimator *d)
{
    memset(d, 0, sizeof(*d));
}

void decimate(struct decimator *d, const int16_t *in, int in_frames,
              int16_t *out)
{
    if (in_frames > MAX_IN_FRAMES) {
        in_frames = MAX_IN_FRAMES;
    }
    in_frames -= in_frames % DECIM_FACTOR;

    for (int ch = 0; ch < 2; ch++) {
        /* History followed by this block, as one continuous signal. */
        memcpy(work, d->hist[ch], sizeof(d->hist[ch]));
        for (int i = 0; i < in_frames; i++) {
            work[DECIM_TAPS - 1 + i] = in[2 * i + ch];
        }

        for (int o = 0; o < in_frames / DECIM_FACTOR; o++) {
            /* Window ends at the last input sample of output period o. */
            const int16_t *x = &work[DECIM_FACTOR * o + DECIM_FACTOR - 1];
            int32_t acc = 1 << 14;                 /* rounding */

            for (int k = 0; k < DECIM_TAPS; k++) {
                acc += (int32_t)coef[k] * x[k];
            }
            acc >>= 15;
            if (acc > INT16_MAX) {
                acc = INT16_MAX;
            } else if (acc < INT16_MIN) {
                acc = INT16_MIN;
            }
            out[2 * o + ch] = (int16_t)acc;
        }

        memcpy(d->hist[ch], &work[in_frames], sizeof(d->hist[ch]));
    }
}
