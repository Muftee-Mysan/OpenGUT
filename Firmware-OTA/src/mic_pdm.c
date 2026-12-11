/*
 * Stereo capture from the two PDM microphones on the OpenGUT PCB.
 *
 * Both mics share one clock and one data line; one answers on the rising
 * clock edge (left), the other on the falling edge (right). The nRF52840
 * PDM peripheral (Zephyr DMIC API) delivers them interleaved L R L R ...
 * Pins and the clock source come from the board overlay (&pdm0).
 *
 * Only built when pdm0 is enabled in the devicetree; other boards use
 * audio_synth.c. Needs in boards/nrf52840dk_nrf52840.conf:
 *   CONFIG_AUDIO=y
 *   CONFIG_AUDIO_DMIC=y
 */

#include <zephyr/devicetree.h>

#if DT_NODE_HAS_STATUS(DT_NODELABEL(pdm0), okay)

#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/device.h>
#include <zephyr/audio/dmic.h>
#include <zephyr/logging/log.h>

#include "audio_capture.h"

LOG_MODULE_REGISTER(mic_pdm, LOG_LEVEL_INF);

/* Blocks the PDM driver can fill before the main loop collects them:
 * 12 x 60 ms = 720 ms of slack for slow SD card writes (12 x 3840 B = 45 KB). */
#define MIC_BLOCK_COUNT  12

K_MEM_SLAB_DEFINE_STATIC(mic_slab, AUDIO_BLOCK_BYTES, MIC_BLOCK_COUNT, 4);

static const struct device *const dmic = DEVICE_DT_GET(DT_NODELABEL(pdm0));

static struct pcm_stream_cfg stream_cfg = {
    .pcm_rate   = AUDIO_SAMPLE_RATE_HZ,
    .pcm_width  = 16,
    .block_size = AUDIO_BLOCK_BYTES,
    .mem_slab   = &mic_slab,
};

static struct dmic_cfg cfg = {
    .io = {
        /* Typical PDM MEMS mic range; the driver picks the clock. */
        .min_pdm_clk_freq = 1000000,
        .max_pdm_clk_freq = 3500000,
        .min_pdm_clk_dc   = 40,
        .max_pdm_clk_dc   = 60,
    },
    .streams = &stream_cfg,
    .channel = {
        .req_num_streams = 1,
        .req_num_chan    = AUDIO_CHANNELS,
    },
};

static bool running;

const char *audio_capture_source(void)
{
    return "PDM microphones";
}

int audio_capture_init(void)
{
    if (!device_is_ready(dmic)) {
        LOG_ERR("PDM device not ready");
        return -ENODEV;
    }

    cfg.channel.req_chan_map_lo =
        dmic_build_channel_map(0, 0, PDM_CHAN_LEFT) |
        dmic_build_channel_map(1, 0, PDM_CHAN_RIGHT);

    int err = dmic_configure(dmic, &cfg);

    if (err) {
        LOG_ERR("dmic_configure failed: %d", err);
        return err;
    }

    LOG_INF("PDM mics ready: %d Hz, %d channels, %d ms blocks",
            AUDIO_SAMPLE_RATE_HZ, AUDIO_CHANNELS,
            AUDIO_BLOCK_FRAMES * 1000 / AUDIO_SAMPLE_RATE_HZ);
    return 0;
}

int audio_capture_start(void)
{
    if (running) {
        return 0;
    }

    int err = dmic_trigger(dmic, DMIC_TRIGGER_START);

    if (err) {
        LOG_ERR("PDM start failed: %d", err);
        return err;
    }
    running = true;
    return 0;
}

int audio_capture_stop(void)
{
    if (!running) {
        return 0;
    }
    running = false;

    int err = dmic_trigger(dmic, DMIC_TRIGGER_STOP);

    if (err) {
        LOG_WRN("PDM stop failed: %d", err);
    }

    /* Hand back any blocks the driver already filled. */
    void *buf;
    size_t size;

    while (dmic_read(dmic, 0, &buf, &size, 50) == 0) {
        k_mem_slab_free(&mic_slab, buf);
    }
    return err;
}

int audio_capture_get_block(struct audio_block *blk, int32_t timeout_ms)
{
    if (!running) {
        return -ENODATA;
    }

    void *buf;
    size_t size;
    int err = dmic_read(dmic, 0, &buf, &size, timeout_ms);

    if (err) {
        return (err == -ETIMEDOUT) ? -EAGAIN : err;
    }

    size_t n = MIN(size, sizeof(blk->s));

    memcpy(blk->s, buf, n);
    if (n < sizeof(blk->s)) {
        memset((uint8_t *)blk->s + n, 0, sizeof(blk->s) - n);
    }
    k_mem_slab_free(&mic_slab, buf);
    return 0;
}

#endif /* pdm0 enabled */
