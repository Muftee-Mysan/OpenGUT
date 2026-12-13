#include "bs_features.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

/* Work buffers, shared by all states (the functions are not reentrant). */
static float fft_re[BSF_N_FFT], fft_im[BSF_N_FFT];
static float twiddle_cos[BSF_N_FFT / 2], twiddle_sin[BSF_N_FFT / 2];
static float sorted_levels[BSF_FLOOR_FRAMES];
static int twiddles_ready;

void bsf_init(bsf_state_t *state)
{
    memset(state, 0, sizeof(*state));
    if (!twiddles_ready) {
        for (int k = 0; k < BSF_N_FFT / 2; k++) {
            twiddle_cos[k] = cosf(-2.0f * 3.14159265358979f * (float)k / (float)BSF_N_FFT);
            twiddle_sin[k] = sinf(-2.0f * 3.14159265358979f * (float)k / (float)BSF_N_FFT);
        }
        twiddles_ready = 1;
    }
}

/* Band-pass: cascaded second-order sections, transposed direct form II. */
static float bandpass(bsf_state_t *state, float x)
{
    for (int s = 0; s < BSF_SOS_SECTIONS; s++) {
        const float *c = BSF_SOS[s];            /* b0 b1 b2 a1 a2 */
        float *z = state->filter_state[s];
        float y = c[0] * x + z[0];
        z[0] = c[1] * x - c[3] * y + z[1];
        z[1] = c[2] * x - c[4] * y;
        x = y;
    }
    return x;
}

/* In-place radix-2 FFT of fft_re / fft_im (BSF_N_FFT points). */
static void fft(void)
{
    for (int i = 1, j = 0; i < BSF_N_FFT; i++) {
        int bit = BSF_N_FFT >> 1;
        for (; j & bit; bit >>= 1)
            j ^= bit;
        j ^= bit;
        if (i < j) {
            float t = fft_re[i]; fft_re[i] = fft_re[j]; fft_re[j] = t;
            t = fft_im[i]; fft_im[i] = fft_im[j]; fft_im[j] = t;
        }
    }
    for (int len = 2; len <= BSF_N_FFT; len <<= 1) {
        int step = BSF_N_FFT / len;
        for (int start = 0; start < BSF_N_FFT; start += len) {
            for (int k = 0; k < len / 2; k++) {
                int a = start + k, b = a + len / 2;
                float wr = twiddle_cos[k * step], wi = twiddle_sin[k * step];
                float tr = fft_re[b] * wr - fft_im[b] * wi;
                float ti = fft_re[b] * wi + fft_im[b] * wr;
                fft_re[b] = fft_re[a] - tr; fft_im[b] = fft_im[a] - ti;
                fft_re[a] += tr; fft_im[a] += ti;
            }
        }
    }
}

/* Log-Mel values of the frame in state->window; returns the frame level. */
static float logmel_frame(const bsf_state_t *state, float *logmel)
{
    for (int i = 0; i < BSF_WIN_LENGTH; i++)
        fft_re[i] = state->window[i] * BSF_HAMMING[i];
    memset(fft_re + BSF_WIN_LENGTH, 0, sizeof(float) * (BSF_N_FFT - BSF_WIN_LENGTH));
    memset(fft_im, 0, sizeof(fft_im));
    fft();
    for (int k = 0; k < BSF_MEL_BINS; k++)      /* power spectrum, kept in fft_re */
        fft_re[k] = fft_re[k] * fft_re[k] + fft_im[k] * fft_im[k];

    const float *weight = BSF_MEL_WEIGHTS;
    float level = 0.0f;
    for (int m = 0; m < BSF_N_MELS; m++) {
        float mel = 0.0f;
        for (int k = 0; k < BSF_MEL_LENGTH[m]; k++)
            mel += *weight++ * fft_re[BSF_MEL_START[m] + k];
        logmel[m] = log10f(mel + BSF_LOG_EPS);
        level += logmel[m];
    }
    return level / (float)BSF_N_MELS;
}

static int compare_floats(const void *a, const void *b)
{
    float x = *(const float *)a, y = *(const float *)b;
    return (x > y) - (x < y);
}

/* Percentile (linear interpolation, as numpy) of the stored frame levels. */
static float background_level(const bsf_state_t *state)
{
    int n = state->level_count;
    memcpy(sorted_levels, state->levels, sizeof(float) * (size_t)n);
    qsort(sorted_levels, (size_t)n, sizeof(float), compare_floats);
    float position = BSF_FLOOR_PERCENTILE / 100.0f * (float)(n - 1);
    int low = (int)position;
    if (low >= n - 1)
        return sorted_levels[n - 1];
    return sorted_levels[low] + (position - (float)low) * (sorted_levels[low + 1] - sorted_levels[low]);
}

/* A second is complete: normalise its frames and append them to the model input. */
static void finish_block(bsf_state_t *state)
{
    const int half = BSF_BLOCK_FRAMES * BSF_N_MELS;
    state->floor = background_level(state);
    memmove(state->clip, state->clip + half, (size_t)(BSF_CLIP_FRAMES * BSF_N_MELS - half));
    int8_t *out = state->clip + BSF_CLIP_FRAMES * BSF_N_MELS - half;
    for (int f = 0; f < BSF_BLOCK_FRAMES; f++) {
        for (int m = 0; m < BSF_N_MELS; m++) {
            float z = (state->block[f][m] - state->floor - BSF_NORM_MEAN[m]) * BSF_NORM_INV_STD[m];
            long q = lrintf(z / BSF_INPUT_SCALE) + BSF_INPUT_ZERO_POINT;
            *out++ = (int8_t)(q < -128 ? -128 : q > 127 ? 127 : q);
        }
    }
    state->block_fill = 0;
    state->n_blocks++;
}

int bsf_push_sample(bsf_state_t *state, int16_t pcm)
{
    memmove(state->window, state->window + 1, sizeof(float) * (BSF_WIN_LENGTH - 1));
    state->window[BSF_WIN_LENGTH - 1] = bandpass(state, (float)pcm / 32768.0f);
    state->n_samples++;

    /* Frame t is centred on the 10 ms cell t: it ends 5 ms after the cell. */
    const uint32_t first = BSF_WIN_LENGTH - (BSF_WIN_LENGTH - BSF_HOP_LENGTH) / 2;
    if (state->n_samples < first || (state->n_samples - first) % BSF_HOP_LENGTH != 0)
        return 0;

    float level = logmel_frame(state, state->block[state->block_fill]);
    state->levels[state->level_pos] = level;
    state->level_pos = (state->level_pos + 1) % BSF_FLOOR_FRAMES;
    if (state->level_count < BSF_FLOOR_FRAMES)
        state->level_count++;

    if (++state->block_fill < BSF_BLOCK_FRAMES)
        return 0;
    finish_block(state);
    return state->n_blocks >= BSF_CLIP_FRAMES / BSF_BLOCK_FRAMES;
}
