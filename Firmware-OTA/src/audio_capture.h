#ifndef AUDIO_CAPTURE_H
#define AUDIO_CAPTURE_H

#include <stdint.h>
#include <zephyr/kernel.h>

/*
 * Stereo microphone capture: left mic = channel 0, right mic = channel 1,
 * interleaved L R L R ... as int16 at AUDIO_SAMPLE_RATE_HZ.
 *
 * Two implementations, picked automatically from the devicetree:
 *   mic_pdm.c     the two PDM microphones (pdm0 enabled, OpenGUT PCB)
 *   audio_synth.c synthetic bowel sounds (boards without pdm0, e.g. the
 *                 Feather), the same signal on both channels
 */

#define AUDIO_SAMPLE_RATE_HZ  16000
#define AUDIO_CHANNELS        2
#define AUDIO_BLOCK_FRAMES    960                                  /* 60 ms */
#define AUDIO_BLOCK_SAMPLES   (AUDIO_BLOCK_FRAMES * AUDIO_CHANNELS)
#define AUDIO_BLOCK_BYTES     (AUDIO_BLOCK_SAMPLES * 2)

struct audio_block {
    int16_t s[AUDIO_BLOCK_SAMPLES];   /* interleaved L R L R ... */
};

/* One-time setup. Capture stays stopped until audio_capture_start().
 * Returns 0 or -errno. */
int audio_capture_init(void);

/* Start / stop the microphones. Stopping saves power between sessions.
 * Both are safe to call when already in that state. */
int audio_capture_start(void);
int audio_capture_stop(void);

/* Wait up to timeout_ms for the next block. Returns 0, -EAGAIN on timeout,
 * or another -errno if capture failed (or isn't running). */
int audio_capture_get_block(struct audio_block *blk, int32_t timeout_ms);

/* Human-readable name of the audio source, for the log. */
const char *audio_capture_source(void);

#endif /* AUDIO_CAPTURE_H */
