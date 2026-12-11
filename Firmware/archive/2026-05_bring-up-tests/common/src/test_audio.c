#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include <zephyr/audio/dmic.h>
#include <zephyr/device.h>
#include <zephyr/drivers/i2s.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "test_audio.h"
#include "test_sd.h"

#define AUDIO_SAMPLE_RATE 16000U
#define AUDIO_SAMPLE_WIDTH 16U
#define AUDIO_CHANNELS 2U
#define AUDIO_BLOCKS_PER_SECOND 10U
#define AUDIO_BYTES_PER_SAMPLE sizeof(int16_t)
#define AUDIO_BLOCK_SIZE (AUDIO_BYTES_PER_SAMPLE * AUDIO_CHANNELS * \
                          (AUDIO_SAMPLE_RATE / AUDIO_BLOCKS_PER_SECOND))
#define AUDIO_BLOCK_COUNT 4U
#define AUDIO_TIMEOUT_MS 2000
#define AUDIO_RECORD_PATH "/SD:/pdm_test.wav"

#define SINE_SAMPLE_RATE 44100U
#define SINE_SAMPLE_COUNT 64U
#define SINE_BLOCK_FRAMES 1024U
#define SINE_BLOCK_SIZE (SINE_BLOCK_FRAMES * AUDIO_CHANNELS * AUDIO_BYTES_PER_SAMPLE)

K_MEM_SLAB_DEFINE_STATIC(audio_rx_slab, AUDIO_BLOCK_SIZE, AUDIO_BLOCK_COUNT, 4);
K_MEM_SLAB_DEFINE_STATIC(audio_tx_slab, AUDIO_BLOCK_SIZE, AUDIO_BLOCK_COUNT, 4);
K_MEM_SLAB_DEFINE_STATIC(sine_tx_slab, SINE_BLOCK_SIZE, AUDIO_BLOCK_COUNT, 4);

static const struct device *i2s_dev;
static bool i2s_initialized;
static int16_t wav_read_buffer[SINE_BLOCK_FRAMES * AUDIO_CHANNELS];

static int16_t sine_data[SINE_SAMPLE_COUNT] = {
      3211,   6392,   9511,  12539,  15446,  18204,  20787,  23169,
     25329,  27244,  28897,  30272,  31356,  32137,  32609,  32767,
     32609,  32137,  31356,  30272,  28897,  27244,  25329,  23169,
     20787,  18204,  15446,  12539,   9511,   6392,   3211,      0,
     -3212,  -6393,  -9512, -12540, -15447, -18205, -20788, -23170,
    -25330, -27245, -28898, -30273, -31357, -32138, -32610, -32767,
    -32610, -32138, -31357, -30273, -28898, -27245, -25330, -23170,
    -20788, -18205, -15447, -12540,  -9512,  -6393,  -3212,     -1,
};

struct wav_header {
    char riff[4];
    uint32_t overall_size;
    char wave[4];
    char fmt_chunk_marker[4];
    uint32_t length_of_fmt;
    uint16_t format_type;
    uint16_t channels;
    uint32_t sample_rate;
    uint32_t byterate;
    uint16_t block_align;
    uint16_t bits_per_sample;
    char data_chunk_header[4];
    uint32_t data_size;
};

struct wav_info {
    uint16_t channels;
    uint32_t sample_rate;
    uint16_t bits_per_sample;
    uint32_t data_size;
};

static int i2s_init(void)
{
    if (i2s_initialized) {
        return 0;
    }

    i2s_dev = DEVICE_DT_GET(DT_ALIAS(i2s_tx));
    if (!device_is_ready(i2s_dev)) {
        return -ENODEV;
    }

    i2s_initialized = true;
    return 0;
}

static int i2s_configure(struct k_mem_slab *slab, uint32_t sample_rate, uint32_t block_size)
{
    struct i2s_config cfg = {
        .word_size = AUDIO_SAMPLE_WIDTH,
        .channels = AUDIO_CHANNELS,
        .format = I2S_FMT_DATA_FORMAT_I2S,
        .frame_clk_freq = sample_rate,
        .block_size = block_size,
        .timeout = AUDIO_TIMEOUT_MS,
        .options = I2S_OPT_FRAME_CLK_MASTER | I2S_OPT_BIT_CLK_MASTER,
        .mem_slab = slab,
    };

    return i2s_configure(i2s_dev, I2S_DIR_TX, &cfg);
}

static int queue_i2s_block(void *block, uint32_t block_size, bool *started, uint32_t *queued)
{
    int ret = i2s_write(i2s_dev, block, block_size);

    if (ret < 0) {
        return ret;
    }

    *queued += 1U;
    if (!(*started) && (*queued >= 2U)) {
        ret = i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_START);
        if (ret < 0) {
            return ret;
        }
        *started = true;
    }

    return 0;
}

static int finish_i2s(bool started, uint32_t queued)
{
    int ret;

    if (!started && (queued == 0U)) {
        return 0;
    }

    if (!started) {
        ret = i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_START);
        if (ret < 0) {
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }
    }

    ret = i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DRAIN);
    if (ret < 0) {
        (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
    }

    return ret;
}

static void fill_sine_block(int16_t *block, uint32_t start_frame)
{
    for (uint32_t frame = 0U; frame < SINE_BLOCK_FRAMES; ++frame) {
        uint32_t left = (start_frame + frame) % SINE_SAMPLE_COUNT;
        uint32_t right = (left + (SINE_SAMPLE_COUNT / 4U)) % SINE_SAMPLE_COUNT;

        block[2U * frame] = sine_data[left] / 2;
        block[(2U * frame) + 1U] = sine_data[right] / 2;
    }
}

int test_audio_play_sine(uint32_t duration_seconds)
{
    uint32_t total_frames = duration_seconds * SINE_SAMPLE_RATE;
    uint32_t frames_generated = 0U;
    uint32_t start_frame = 0U;
    uint32_t queued = 0U;
    bool started = false;
    int ret = i2s_init();

    if (ret < 0) {
        return ret;
    }

    ret = i2s_configure(&sine_tx_slab, SINE_SAMPLE_RATE, SINE_BLOCK_SIZE);
    if (ret < 0) {
        return ret;
    }

    while (frames_generated < total_frames) {
        void *block = NULL;
        uint32_t frames_this_block = MIN(SINE_BLOCK_FRAMES, total_frames - frames_generated);

        ret = k_mem_slab_alloc(&sine_tx_slab, &block, K_FOREVER);
        if (ret < 0) {
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }

        fill_sine_block((int16_t *)block, start_frame);
        if (frames_this_block < SINE_BLOCK_FRAMES) {
            int16_t *samples = (int16_t *)block;

            for (uint32_t frame = frames_this_block; frame < SINE_BLOCK_FRAMES; ++frame) {
                samples[2U * frame] = 0;
                samples[(2U * frame) + 1U] = 0;
            }
        }

        ret = queue_i2s_block(block, SINE_BLOCK_SIZE, &started, &queued);
        if (ret < 0) {
            k_mem_slab_free(&sine_tx_slab, block);
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }

        frames_generated += frames_this_block;
        start_frame = (start_frame + frames_this_block) % SINE_SAMPLE_COUNT;
    }

    return finish_i2s(started, queued);
}

static void create_wav_header(struct wav_header *header, uint32_t pcm_size)
{
    memcpy(header->riff, "RIFF", sizeof(header->riff));
    header->overall_size = pcm_size + 36U;
    memcpy(header->wave, "WAVE", sizeof(header->wave));
    memcpy(header->fmt_chunk_marker, "fmt ", sizeof(header->fmt_chunk_marker));
    header->length_of_fmt = 16U;
    header->format_type = 1U;
    header->channels = AUDIO_CHANNELS;
    header->sample_rate = AUDIO_SAMPLE_RATE;
    header->byterate = AUDIO_SAMPLE_RATE * AUDIO_CHANNELS * (AUDIO_SAMPLE_WIDTH / 8U);
    header->block_align = AUDIO_CHANNELS * (AUDIO_SAMPLE_WIDTH / 8U);
    header->bits_per_sample = AUDIO_SAMPLE_WIDTH;
    memcpy(header->data_chunk_header, "data", sizeof(header->data_chunk_header));
    header->data_size = pcm_size;
}

static int write_wav_header(struct fs_file_t *file, uint32_t pcm_size)
{
    struct wav_header header;
    ssize_t written;

    create_wav_header(&header, pcm_size);
    written = fs_write(file, &header, sizeof(header));
    if (written < 0) {
        return (int)written;
    }

    return (size_t)written == sizeof(header) ? 0 : -ENOSPC;
}

int test_audio_record_pdm_until(test_audio_stop_cb_t stop_cb, void *context)
{
    const struct device *dmic_dev = DEVICE_DT_GET(DT_NODELABEL(pdm0));
    struct fs_file_t file;
    struct pcm_stream_cfg stream = {
        .pcm_rate = AUDIO_SAMPLE_RATE,
        .pcm_width = AUDIO_SAMPLE_WIDTH,
        .block_size = AUDIO_BLOCK_SIZE,
        .mem_slab = &audio_rx_slab,
    };
    struct dmic_cfg cfg = {
        .io = {
            .min_pdm_clk_freq = 1000000,
            .max_pdm_clk_freq = 3500000,
            .min_pdm_clk_dc = 40,
            .max_pdm_clk_dc = 60,
        },
        .streams = &stream,
        .channel = {
            .req_num_streams = 1,
            .req_num_chan = AUDIO_CHANNELS,
            .req_chan_map_lo = dmic_build_channel_map(0, 0, PDM_CHAN_LEFT) |
                               dmic_build_channel_map(1, 0, PDM_CHAN_RIGHT),
        },
    };
    uint32_t total_pcm_size = 0U;
    int ret;

    if (!device_is_ready(dmic_dev)) {
        return -ENODEV;
    }

    ret = test_sd_init();
    if (ret < 0) {
        return ret;
    }

    fs_file_t_init(&file);
    ret = fs_open(&file, AUDIO_RECORD_PATH, FS_O_CREATE | FS_O_WRITE | FS_O_TRUNC);
    if (ret < 0) {
        return ret;
    }

    ret = write_wav_header(&file, 0U);
    if (ret < 0) {
        (void)fs_close(&file);
        return ret;
    }

    ret = dmic_configure(dmic_dev, &cfg);
    if (ret < 0) {
        (void)fs_close(&file);
        return ret;
    }

    ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_START);
    if (ret < 0) {
        (void)fs_close(&file);
        return ret;
    }

    while ((stop_cb == NULL) || !stop_cb(context)) {
        void *buffer = NULL;
        uint32_t size = 0U;
        ssize_t written;

        ret = dmic_read(dmic_dev, 0, &buffer, &size, 1000);
        if (ret < 0) {
            (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
            (void)fs_close(&file);
            return ret;
        }

        written = fs_write(&file, buffer, size);
        k_mem_slab_free(&audio_rx_slab, buffer);
        if (written < 0) {
            (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
            (void)fs_close(&file);
            return (int)written;
        }

        if ((uint32_t)written != size) {
            (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
            (void)fs_close(&file);
            return -ENOSPC;
        }

        total_pcm_size += size;
    }

    ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
    if (ret < 0) {
        (void)fs_close(&file);
        return ret;
    }

    ret = fs_seek(&file, 0, FS_SEEK_SET);
    if (ret == 0) {
        ret = write_wav_header(&file, total_pcm_size);
    }
    if (ret == 0) {
        ret = fs_sync(&file);
    }

    (void)fs_close(&file);
    return ret;
}

int test_audio_live_monitor_until(test_audio_stop_cb_t stop_cb, void *context)
{
    const struct device *dmic_dev = DEVICE_DT_GET(DT_NODELABEL(pdm0));
    struct pcm_stream_cfg stream = {
        .pcm_rate = AUDIO_SAMPLE_RATE,
        .pcm_width = AUDIO_SAMPLE_WIDTH,
        .block_size = AUDIO_BLOCK_SIZE,
        .mem_slab = &audio_rx_slab,
    };
    struct dmic_cfg cfg = {
        .io = {
            .min_pdm_clk_freq = 1000000,
            .max_pdm_clk_freq = 3500000,
            .min_pdm_clk_dc = 40,
            .max_pdm_clk_dc = 60,
        },
        .streams = &stream,
        .channel = {
            .req_num_streams = 1,
            .req_num_chan = AUDIO_CHANNELS,
            .req_chan_map_lo = dmic_build_channel_map(0, 0, PDM_CHAN_LEFT) |
                               dmic_build_channel_map(1, 0, PDM_CHAN_RIGHT),
        },
    };
    bool started = false;
    uint32_t queued = 0U;
    int ret = i2s_init();

    if (ret < 0) {
        return ret;
    }

    if (!device_is_ready(dmic_dev)) {
        return -ENODEV;
    }

    ret = i2s_configure(&audio_tx_slab, AUDIO_SAMPLE_RATE, AUDIO_BLOCK_SIZE);
    if (ret < 0) {
        return ret;
    }

    ret = dmic_configure(dmic_dev, &cfg);
    if (ret < 0) {
        return ret;
    }

    ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_START);
    if (ret < 0) {
        return ret;
    }

    while ((stop_cb == NULL) || !stop_cb(context)) {
        void *capture = NULL;
        void *tx_block = NULL;
        uint32_t size = 0U;

        ret = dmic_read(dmic_dev, 0, &capture, &size, 1000);
        if (ret < 0) {
            (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }

        ret = k_mem_slab_alloc(&audio_tx_slab, &tx_block, K_FOREVER);
        if (ret < 0) {
            k_mem_slab_free(&audio_rx_slab, capture);
            (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }

        memcpy(tx_block, capture, MIN(size, AUDIO_BLOCK_SIZE));
        k_mem_slab_free(&audio_rx_slab, capture);

        ret = queue_i2s_block(tx_block, AUDIO_BLOCK_SIZE, &started, &queued);
        if (ret < 0) {
            k_mem_slab_free(&audio_tx_slab, tx_block);
            (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }
    }

    ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
    if (ret < 0) {
        (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
        return ret;
    }

    return finish_i2s(started, queued);
}

static int parse_simple_wav_header(struct fs_file_t *file, struct wav_info *info)
{
    struct wav_header header;
    ssize_t bytes_read = fs_read(file, &header, sizeof(header));

    if (bytes_read != (ssize_t)sizeof(header)) {
        return -EIO;
    }

    if ((memcmp(header.riff, "RIFF", 4) != 0) ||
        (memcmp(header.wave, "WAVE", 4) != 0) ||
        (memcmp(header.fmt_chunk_marker, "fmt ", 4) != 0) ||
        (memcmp(header.data_chunk_header, "data", 4) != 0)) {
        return -EINVAL;
    }

    if ((header.format_type != 1U) ||
        (header.bits_per_sample != 16U) ||
        ((header.channels != 1U) && (header.channels != 2U))) {
        return -ENOTSUP;
    }

    info->channels = header.channels;
    info->sample_rate = header.sample_rate;
    info->bits_per_sample = header.bits_per_sample;
    info->data_size = header.data_size;
    return 0;
}

static void convert_to_stereo(int16_t *out, const int16_t *in, uint32_t frames, uint16_t channels)
{
    uint32_t frame;

    for (frame = 0U; frame < frames; ++frame) {
        if (channels == 2U) {
            out[2U * frame] = in[2U * frame];
            out[(2U * frame) + 1U] = in[(2U * frame) + 1U];
        } else {
            out[2U * frame] = in[frame];
            out[(2U * frame) + 1U] = in[frame];
        }
    }

    for (; frame < SINE_BLOCK_FRAMES; ++frame) {
        out[2U * frame] = 0;
        out[(2U * frame) + 1U] = 0;
    }
}

int test_audio_play_wav(const char *path, uint32_t duration_seconds)
{
    struct fs_file_t file;
    struct wav_info info;
    uint32_t remaining;
    uint32_t queued = 0U;
    bool started = false;
    int ret = i2s_init();

    if (ret < 0) {
        return ret;
    }

    ret = test_sd_init();
    if (ret < 0) {
        return ret;
    }

    fs_file_t_init(&file);
    ret = fs_open(&file, path != NULL ? path : TEST_AUDIO_WAV_PATH, FS_O_READ);
    if (ret < 0) {
        return ret;
    }

    ret = parse_simple_wav_header(&file, &info);
    if (ret < 0) {
        (void)fs_close(&file);
        return ret;
    }

    ret = i2s_configure(&sine_tx_slab, info.sample_rate, SINE_BLOCK_SIZE);
    if (ret < 0) {
        (void)fs_close(&file);
        return ret;
    }

    remaining = info.data_size;
    if (duration_seconds != 0U) {
        uint32_t max_bytes = duration_seconds * info.sample_rate * info.channels * AUDIO_BYTES_PER_SAMPLE;

        remaining = MIN(remaining, max_bytes);
    }

    while (remaining > 0U) {
        void *tx_block = NULL;
        uint32_t bytes_per_frame = info.channels * AUDIO_BYTES_PER_SAMPLE;
        uint32_t frames = MIN(SINE_BLOCK_FRAMES, remaining / bytes_per_frame);
        uint32_t bytes_to_read = frames * bytes_per_frame;
        ssize_t bytes_read;

        ret = k_mem_slab_alloc(&sine_tx_slab, &tx_block, K_FOREVER);
        if (ret < 0) {
            (void)fs_close(&file);
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }

        bytes_read = fs_read(&file, wav_read_buffer, bytes_to_read);
        if (bytes_read <= 0) {
            k_mem_slab_free(&sine_tx_slab, tx_block);
            break;
        }

        frames = (uint32_t)bytes_read / bytes_per_frame;
        convert_to_stereo((int16_t *)tx_block, wav_read_buffer, frames, info.channels);

        ret = queue_i2s_block(tx_block, SINE_BLOCK_SIZE, &started, &queued);
        if (ret < 0) {
            k_mem_slab_free(&sine_tx_slab, tx_block);
            (void)fs_close(&file);
            (void)i2s_trigger(i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
            return ret;
        }

        remaining -= (uint32_t)bytes_read;
    }

    ret = finish_i2s(started, queued);
    (void)fs_close(&file);
    return ret;
}
