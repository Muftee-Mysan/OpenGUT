/*
 * Copyright (c) 2025 Endress+Hauser AG
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#include <ff.h>
#include <zephyr/device.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/storage/disk_access.h>
#include <string.h>
#include <stdio.h>
#include <zephyr/drivers/i2s.h>

LOG_MODULE_REGISTER(gut_sound_player);

// -------------------- Audio Configuration Constants --------------------
#define MAX_SAMPLE_RATE   16000
#define SAMPLE_BIT_WIDTH  16

// -------------------- File System --------------------
#define AUTOMOUNT_NODE DT_NODELABEL(ffs1)
FS_FSTAB_DECLARE_ENTRY(AUTOMOUNT_NODE);

#define FILE_PATH "/SD:/loud.wav"

// -------------------- WAV Header --------------------
struct wav_header {
    char riff[4];            // "RIFF"
    uint32_t overall_size;   // file size - 8 bytes
    char wave[4];            // "WAVE"
    char fmt_chunk_marker[4];// "fmt "
    uint32_t length_of_fmt;  // length of format data (16 for PCM)
    uint16_t format_type;    // 1 = PCM
    uint16_t channels;       // 1 = mono, 2 = stereo
    uint32_t sample_rate;    // e.g., 16000
    uint32_t byterate;       // sample_rate * channels * bytes_per_sample
    uint16_t block_align;    // channels * bytes_per_sample
    uint16_t bits_per_sample;// 16
    char data_chunk_header[4];// "data"
    uint32_t data_size;      // size of audio data in bytes
};

// -------------------- I2S Playback --------------------
// One playback block = 100 ms of mono samples, expanded to stereo
#define I2S_PLAY_MONO_SAMPLES   (MAX_SAMPLE_RATE / 10)           // 1600 samples
#define I2S_PLAY_MONO_BYTES     (I2S_PLAY_MONO_SAMPLES * (int)sizeof(int16_t)) // 3200 bytes
#define I2S_PLAY_BLOCK_SIZE     (I2S_PLAY_MONO_BYTES * 2)        // 6400 bytes stereo
#define I2S_PLAY_NUM_BLOCKS     4

K_MEM_SLAB_DEFINE_STATIC(i2s_tx_slab, I2S_PLAY_BLOCK_SIZE, I2S_PLAY_NUM_BLOCKS, 4);

/* Mono read buffer — static so it doesn't consume stack */
static int16_t mono_read_buf[I2S_PLAY_MONO_SAMPLES];

static int run_i2s_playback(void)
{
    const struct device *dev_i2s = DEVICE_DT_GET(DT_ALIAS(i2s_tx));
    struct i2s_config i2s_cfg;
    struct fs_file_t file;
    struct wav_header hdr;
    ssize_t bytes_read;
    int ret;
    int queued = 0;
    bool started = false;

    if (!device_is_ready(dev_i2s)) {
        LOG_ERR("I2S device not ready");
        return -ENODEV;
    }

    /* Configure I2S: 16 kHz stereo, 16-bit, master clock */
    i2s_cfg.word_size      = 16U;
    i2s_cfg.channels       = 2U;
    i2s_cfg.format         = I2S_FMT_DATA_FORMAT_I2S;
    i2s_cfg.frame_clk_freq = MAX_SAMPLE_RATE;
    i2s_cfg.block_size     = I2S_PLAY_BLOCK_SIZE;
    i2s_cfg.timeout        = 2000;
    i2s_cfg.options        = I2S_OPT_FRAME_CLK_MASTER | I2S_OPT_BIT_CLK_MASTER;
    i2s_cfg.mem_slab       = &i2s_tx_slab;

    ret = i2s_configure(dev_i2s, I2S_DIR_TX, &i2s_cfg);
    if (ret < 0) {
        LOG_ERR("Failed to configure I2S: %d", ret);
        return ret;
    }

    /* Open the gut sounds WAV file */
    fs_file_t_init(&file);
    ret = fs_open(&file, FILE_PATH, FS_O_READ);
    if (ret < 0) {
        LOG_ERR("Failed to open WAV file for playback: %d", ret);
        return ret;
    }

    /* Skip WAV header */
    bytes_read = fs_read(&file, &hdr, sizeof(hdr));
    if (bytes_read < (ssize_t)sizeof(hdr)) {
        LOG_ERR("Failed to read WAV header");
        fs_close(&file);
        return -EIO;
    }

    printk("Playback: %u Hz, %u ch, %u bytes PCM\n",
           hdr.sample_rate, hdr.channels, hdr.data_size);

    /* Stream until EOF */
    while (true) {
        void *tx_block;
        int16_t *stereo;

        bytes_read = fs_read(&file, mono_read_buf, I2S_PLAY_MONO_BYTES);
        if (bytes_read <= 0) {
            break; /* EOF or read error */
        }

        int samples = bytes_read / (int)sizeof(int16_t);

        ret = k_mem_slab_alloc(&i2s_tx_slab, &tx_block, K_FOREVER);
        if (ret < 0) {
            LOG_ERR("Failed to allocate I2S TX block: %d", ret);
            break;
        }

        stereo = (int16_t *)tx_block;

        /* Duplicate mono sample to both L and R channels */
        for (int i = 0; i < samples; i++) {
            stereo[2 * i]     = mono_read_buf[i]; /* Left  */
            stereo[2 * i + 1] = mono_read_buf[i]; /* Right */
        }
        /* Zero-pad if short read */
        for (int i = samples; i < I2S_PLAY_MONO_SAMPLES; i++) {
            stereo[2 * i]     = 0;
            stereo[2 * i + 1] = 0;
        }

        ret = i2s_write(dev_i2s, tx_block, I2S_PLAY_BLOCK_SIZE);
        if (ret < 0) {
            LOG_ERR("i2s_write failed: %d", ret);
            k_mem_slab_free(&i2s_tx_slab, tx_block);
            break;
        }

        queued++;
        if (!started && queued >= 2) {
            ret = i2s_trigger(dev_i2s, I2S_DIR_TX, I2S_TRIGGER_START);
            if (ret < 0) {
                LOG_ERR("I2S START trigger failed: %d", ret);
                fs_close(&file);
                return ret;
            }
            LOG_INF("I2S playback started");
            started = true;
        }
    }

    /* Drain any remaining queued blocks before stopping */
    if (started) {
        ret = i2s_trigger(dev_i2s, I2S_DIR_TX, I2S_TRIGGER_DRAIN);
        if (ret < 0) {
            LOG_WRN("I2S DRAIN trigger failed: %d", ret);
        }
    }

    fs_close(&file);
    LOG_INF("I2S playback complete");
    return 0;
}

// -------------------- Main --------------------
int main(void)
{
    int ret;

    LOG_INF("Gut Sound Player");
    printk("Playing gut sounds from SD card\n");

    ret = run_i2s_playback();
    if (ret < 0) {
        LOG_ERR("I2S playback failed: %d", ret);
        return ret;
    }

    LOG_INF("Done");
    return 0;
}
