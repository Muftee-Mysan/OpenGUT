/*
 * Whole-system timing on the board: feature extraction (bs_features.c)
 * plus the model deployed from Edge Impulse as a C++ library.
 *
 * This replaces src/main.cpp of Edge Impulse's
 * example-standalone-inferencing-zephyr. It feeds pseudo-random noise in
 * place of microphone samples (the cost does not depend on the signal),
 * and prints over the serial port, every few seconds:
 *     features   ms of processing per second of audio
 *     model      ms per inference (one inference per second of audio)
 *     total      ms of processing per second of audio
 *
 * Next to this file in src/: bs_features.c, bs_features.h and
 * bs_feature_tables.h; add src/bs_features.c to target_sources in
 * CMakeLists.txt.
 */
#include <version.h>
#if (KERNEL_VERSION_MAJOR > 3) || ((KERNEL_VERSION_MAJOR == 3) && (KERNEL_VERSION_MINOR >= 1))
#include <zephyr/kernel.h>
#else
#include <zephyr.h>
#endif
#include "edge-impulse-sdk/classifier/ei_run_classifier.h"
#ifdef EI_NORDIC
#include <nrfx_clock.h>
#endif

#include "bs_features.h"

#define SECONDS_PER_MEASUREMENT 5

static bsf_state_t state;

/* Stand-in for the microphone: noise at about -24 dBFS. */
static int16_t next_sample(void)
{
    static uint32_t seed = 1;
    seed = seed * 1664525u + 1013904223u;
    return (int16_t)(((int32_t)(seed >> 16) - 32768) / 16);
}

/* Edge Impulse takes unquantized features and quantizes them itself. */
static int get_model_input(size_t offset, size_t length, float *out_ptr)
{
    for (size_t i = 0; i < length; i++) {
        out_ptr[i] = ((float)state.clip[offset + i] - (float)BSF_INPUT_ZERO_POINT) * BSF_INPUT_SCALE;
    }
    return 0;
}

int main()
{
    setvbuf(stdout, NULL, _IONBF, 0);

#if (KERNEL_VERSION_MAJOR < 3)
#ifdef CONFIG_SOC_NRF5340_CPUAPP
    // Switch CPU core clock to 128 MHz (only for NCS < 3.0.0)
    nrfx_clock_divider_set(NRF_CLOCK_DOMAIN_HFCLK, NRF_CLOCK_HFCLK_DIV_1);
#endif
#endif

    printk("FISC-Net-SP whole-system benchmark\n");
    if (EI_CLASSIFIER_DSP_INPUT_FRAME_SIZE != BSF_CLIP_FRAMES * BSF_N_MELS) {
        printk("Model input is %d values, the feature code makes %d\n",
               EI_CLASSIFIER_DSP_INPUT_FRAME_SIZE, BSF_CLIP_FRAMES * BSF_N_MELS);
        return 1;
    }

#if EI_CLASSIFIER_FREEFORM_OUTPUT
    /* The model's 200 frame probabilities are written here. */
    static matrix_t output(ei_default_impulse.impulse->freeform_outputs[0], 1);
    ei_set_freeform_output(&output, 1);
#endif

    bsf_init(&state);
    ei_impulse_result_t result = { 0 };

    while (1) {
        int64_t start = k_uptime_get();
        for (int i = 0; i < SECONDS_PER_MEASUREMENT * BSF_SAMPLE_RATE; i++) {
            bsf_push_sample(&state, next_sample());
        }
        int features_ms = (int)(k_uptime_get() - start) / SECONDS_PER_MEASUREMENT;

        signal_t signal;
        signal.total_length = EI_CLASSIFIER_DSP_INPUT_FRAME_SIZE;
        signal.get_data = &get_model_input;
        start = k_uptime_get();
        EI_IMPULSE_ERROR res = run_classifier(&signal, &result, false);
        int model_ms = (int)(k_uptime_get() - start);
        if (res != 0) {
            printk("run_classifier returned: %d\n", res);
            return 1;
        }

        printk("features: %d ms per second of audio | model: %d ms per inference "
               "(SDK: %d ms) | total: %d ms per second of audio\n",
               features_ms, model_ms, result.timing.classification, features_ms + model_ms);
#if EI_CLASSIFIER_FREEFORM_OUTPUT
        printk("    first outputs: %.3f %.3f %.3f %.3f\n", (double)output.buffer[0], (double)output.buffer[1],
               (double)output.buffer[2], (double)output.buffer[3]);
#endif
        k_msleep(2000);
    }
}
