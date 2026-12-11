#ifndef STREAM_DSP_H
#define STREAM_DSP_H

#include <stdint.h>

/*
 * 4:1 decimation for the live stream: interleaved stereo int16 at the
 * microphone rate (16 kHz) in, interleaved stereo at 4 kHz out.
 * A 63-tap low-pass FIR (Kaiser window) keeps what 4 kHz can carry:
 * flat to 1 kHz, -0.7 dB at 1.5 kHz, -6 dB at 1.8 kHz, below -75 dB from
 * 2.5 kHz (so nothing above the 2 kHz limit folds back into the audio).
 */

#define DECIM_FACTOR 4
#define DECIM_TAPS   63

struct decimator {
    int16_t hist[2][DECIM_TAPS - 1];   /* last input samples, per channel */
};

void decimator_reset(struct decimator *d);

/* in_frames must be a multiple of DECIM_FACTOR. Writes
 * in_frames / DECIM_FACTOR stereo frames to out. */
void decimate(struct decimator *d, const int16_t *in, int in_frames,
              int16_t *out);

#endif /* STREAM_DSP_H */
