/*
 * Host-side test driver for bs_features.c, used by check_c_features.py:
 * reads 16-bit 8 kHz PCM from a file and writes, for every full second,
 * the 100 x 40 log-Mel frames (float32), the background level (float32)
 * and the 200 x 40 model input (int8).
 *
 *     test_host input.pcm output.bin
 */
#include <stdio.h>

#include "bs_features.h"

static bsf_state_t state;

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "usage: %s input.pcm output.bin\n", argv[0]);
        return 1;
    }
    FILE *in = fopen(argv[1], "rb"), *out = fopen(argv[2], "wb");
    if (!in || !out) {
        perror("open");
        return 1;
    }
    bsf_init(&state);
    int16_t pcm;
    uint32_t blocks = 0;
    while (fread(&pcm, sizeof(pcm), 1, in) == 1) {
        bsf_push_sample(&state, pcm);
        if (state.n_blocks != blocks) {
            blocks = state.n_blocks;
            fwrite(state.block, sizeof(state.block), 1, out);
            fwrite(&state.floor, sizeof(state.floor), 1, out);
            fwrite(state.clip, sizeof(state.clip), 1, out);
        }
    }
    fclose(in);
    fclose(out);
    return 0;
}
