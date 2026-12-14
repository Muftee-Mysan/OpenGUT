#include <ctype.h>
#include <errno.h>
#include <math.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>

#include <zephyr/audio/dmic.h>
#include <zephyr/device.h>
#include <zephyr/drivers/i2s.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "i2s_tx_mem.h"
#include "PDM.h"
#include "SD.h"
#include "imu_log.h"

#define PDM_SAMPLE_WIDTH 16U
#define PDM_MONO_CHANNELS 1U
#define PDM_STEREO_CHANNELS 2U
#define PDM_READ_TIMEOUT_MS 1000
#define PDM_BLOCKS_PER_SECOND 10U
#define PDM_BYTES_PER_SAMPLE sizeof(int16_t)
#define PDM_BLOCK_SIZE(sample_rate, channels) \
    (PDM_BYTES_PER_SAMPLE * (channels) * ((sample_rate) / PDM_BLOCKS_PER_SECOND))
#define PDM_BLOCK_COUNT 4U
#define PDM_MIN_SAMPLE_RATE 8000U
#define PDM_MAX_SAMPLE_RATE 16000U
#define PDM_MAX_BLOCK_FRAMES (PDM_MAX_SAMPLE_RATE / PDM_BLOCKS_PER_SECOND)
#define PDM_RECORD_MAX_TRIES 100U
#define PDM_RECORD_SYNC_BLOCKS 50U /* flush the recording to the card every 5 s */
#define PDM_FILE_PATH_MAX_LEN 80U
#define PDM_LOOPBACK_TIMEOUT_MS 2000
#define PDM_LOOPBACK_ALLOC_TIMEOUT_MS 200

/* Live stream: low-pass + decimate the capture down to 4 kHz. */
#define PDM_STREAM_MAX_FRAMES_PER_PACKET 60U
#define PDM_STREAM_CUTOFF_HZ 1800.0f
#define PDM_FIR_TAPS_PER_FACTOR 32U
#define PDM_PI 3.14159265f
#define PDM_FIR_MAX_TAPS (PDM_FIR_TAPS_PER_FACTOR * (PDM_MAX_SAMPLE_RATE / PDM_STREAM_SAMPLE_RATE))

#define PDM_THREAD_STACK_SIZE 3072
#define PDM_THREAD_PRIORITY K_PRIO_PREEMPT(1)
#define PDM_CMD_QUEUE_DEPTH 4

/* Ambient mic MK1 (SELECT tied to GND) is the left channel, body mic MK2 (SELECT tied to VDD) the right. */
#define PDM_AMBIENT_MIC_CHANNEL PDM_CHAN_LEFT
#define PDM_BODY_MIC_CHANNEL PDM_CHAN_RIGHT

typedef enum {
    PDM_CMD_RECORD_START = 0,
    PDM_CMD_RECORD_STOP,
    PDM_CMD_LOOPBACK_START,
    PDM_CMD_LOOPBACK_STOP,
    PDM_CMD_STREAM_START,
    PDM_CMD_STREAM_STOP,
} pdm_cmd_type_t;

struct pdm_cmd {
    pdm_cmd_type_t type;
    bool wait;
    pdm_stream_sink_t sink;
    uint16_t frames_per_packet;
    char path[PDM_FILE_PATH_MAX_LEN];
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

K_MEM_SLAB_DEFINE_STATIC(pdm_mem_slab,
                         PDM_BLOCK_SIZE(PDM_MAX_SAMPLE_RATE, PDM_STEREO_CHANNELS),
                         PDM_BLOCK_COUNT,
                         4);

/* On the I2S output memory shared with playback (i2s_tx_mem.c). */
static struct k_mem_slab loopback_tx_slab;
BUILD_ASSERT(PDM_BLOCK_SIZE(PDM_MAX_SAMPLE_RATE, PDM_STEREO_CHANNELS) * PDM_BLOCK_COUNT <=
             I2S_TX_MEM_BYTES);

K_MSGQ_DEFINE(pdm_cmd_queue, sizeof(struct pdm_cmd), PDM_CMD_QUEUE_DEPTH, 4);
K_SEM_DEFINE(pdm_cmd_done, 0, 1);
K_MUTEX_DEFINE(pdm_api_lock);
K_THREAD_STACK_DEFINE(pdm_thread_stack, PDM_THREAD_STACK_SIZE);

static struct k_thread pdm_thread;
static const struct device *dmic_dev;
static const struct device *loopback_i2s_dev;
static struct pcm_stream_cfg capture_stream;
static struct dmic_cfg capture_cfg;
static uint32_t capture_rate;
static pdm_mics_t record_mics;
static bool pdm_initialized;
static bool capture_running;
static int cmd_result;

/* Recorder (capture thread only, apart from the flag) */
static volatile bool recording;
static struct fs_file_t record_file;
static uint32_t record_pcm_size;
static uint32_t record_frames;
static uint32_t record_blocks_since_sync;
static int record_error;
static int16_t mono_buffer[PDM_MAX_BLOCK_FRAMES];

/* Loopback */
static volatile bool loopback_active;
static bool loopback_started;
static uint32_t loopback_queued;

/* Stream */
static volatile bool streaming;
static pdm_stream_sink_t stream_sink;
static uint16_t stream_frames_per_packet;
static uint32_t stream_first_frame;
static uint16_t stream_fill;
static int16_t stream_packet[PDM_STREAM_MAX_FRAMES_PER_PACKET * PDM_STREAM_CHANNELS];

/* Decimating FIR: history is stored twice so each window is contiguous. */
static int16_t fir_taps[PDM_FIR_MAX_TAPS];
static int16_t fir_history[PDM_STREAM_CHANNELS][2U * PDM_FIR_MAX_TAPS];
static uint32_t fir_length;
static uint32_t fir_pos;
static uint32_t decimation_factor;
static uint32_t decimation_phase;

static void create_wav_header(struct wav_header *header,
                              uint16_t channels,
                              uint32_t sample_rate,
                              uint32_t pcm_data_size)
{
    memcpy(header->riff, "RIFF", sizeof(header->riff));
    header->overall_size = pcm_data_size + 36U;
    memcpy(header->wave, "WAVE", sizeof(header->wave));
    memcpy(header->fmt_chunk_marker, "fmt ", sizeof(header->fmt_chunk_marker));
    header->length_of_fmt = 16U;
    header->format_type = 1U;
    header->channels = channels;
    header->sample_rate = sample_rate;
    header->byterate = sample_rate * channels * (PDM_SAMPLE_WIDTH / 8U);
    header->block_align = channels * (PDM_SAMPLE_WIDTH / 8U);
    header->bits_per_sample = PDM_SAMPLE_WIDTH;
    memcpy(header->data_chunk_header, "data", sizeof(header->data_chunk_header));
    header->data_size = pcm_data_size;
}

static int write_wav_header(struct fs_file_t *file,
                            uint16_t channels,
                            uint32_t sample_rate,
                            uint32_t pcm_data_size)
{
    struct wav_header header;
    ssize_t written;

    create_wav_header(&header, channels, sample_rate, pcm_data_size);

    written = fs_write(file, &header, sizeof(header));
    if (written < 0) {
        return (int)written;
    }

    if ((size_t)written != sizeof(header)) {
        return -ENOSPC;
    }

    return 0;
}

static int finalize_wav_file(struct fs_file_t *file,
                             uint16_t channels,
                             uint32_t sample_rate,
                             uint32_t pcm_data_size)
{
    int ret = fs_seek(file, 0, FS_SEEK_SET);
    if (ret < 0) {
        return ret;
    }

    ret = write_wav_header(file, channels, sample_rate, pcm_data_size);
    if (ret < 0) {
        return ret;
    }

    ret = fs_seek(file, 0, FS_SEEK_END);
    if (ret < 0) {
        return ret;
    }

    return fs_sync(file);
}

static uint16_t record_channels(void)
{
    return (record_mics == PDM_MICS_STEREO) ? PDM_STEREO_CHANNELS : PDM_MONO_CHANNELS;
}

static void fir_design(void)
{
    float taps[PDM_FIR_MAX_TAPS];
    float sum = 0.0f;
    float cutoff = PDM_STREAM_CUTOFF_HZ / (float)capture_rate;
    float middle;

    decimation_factor = capture_rate / PDM_STREAM_SAMPLE_RATE;
    fir_length = (PDM_FIR_TAPS_PER_FACTOR * decimation_factor) - 1U;
    middle = (float)(fir_length - 1U) / 2.0f;

    /* Hamming-windowed sinc low-pass, normalised to unity gain at DC. */
    for (uint32_t n = 0U; n < fir_length; ++n) {
        float x = (float)n - middle;
        float sinc = (x == 0.0f) ? (2.0f * cutoff)
                                 : (sinf(2.0f * PDM_PI * cutoff * x) / (PDM_PI * x));
        float window = 0.54f - 0.46f * cosf(2.0f * PDM_PI * (float)n / (float)(fir_length - 1U));

        taps[n] = sinc * window;
        sum += taps[n];
    }

    for (uint32_t n = 0U; n < fir_length; ++n) {
        fir_taps[n] = (int16_t)lroundf((taps[n] / sum) * 32767.0f);
    }
}

static void stream_reset(void)
{
    memset(fir_history, 0, sizeof(fir_history));
    fir_pos = 0U;
    decimation_phase = 0U;
    stream_first_frame = 0U;
    stream_fill = 0U;
}

static int16_t fir_output(const int16_t *window)
{
    int32_t acc = 0;

    for (uint32_t n = 0U; n < fir_length; ++n) {
        acc += (int32_t)window[n] * fir_taps[n];
    }

    acc = (acc + (1 << 14)) >> 15;
    return (int16_t)CLAMP(acc, INT16_MIN, INT16_MAX);
}

static void stream_process_block(const int16_t *frames, uint32_t frame_count)
{
    for (uint32_t frame = 0U; frame < frame_count; ++frame) {
        for (uint32_t ch = 0U; ch < PDM_STREAM_CHANNELS; ++ch) {
            int16_t sample = frames[(PDM_STREAM_CHANNELS * frame) + ch];

            fir_history[ch][fir_pos] = sample;
            fir_history[ch][fir_pos + fir_length] = sample;
        }

        fir_pos = (fir_pos + 1U) % fir_length;

        if (++decimation_phase < decimation_factor) {
            continue;
        }

        decimation_phase = 0U;

        for (uint32_t ch = 0U; ch < PDM_STREAM_CHANNELS; ++ch) {
            stream_packet[(PDM_STREAM_CHANNELS * stream_fill) + ch] =
                fir_output(&fir_history[ch][fir_pos]);
        }

        if (++stream_fill == stream_frames_per_packet) {
            stream_sink(stream_first_frame, stream_packet, stream_fill);
            stream_first_frame += stream_fill;
            stream_fill = 0U;
        }
    }
}

static int capture_start(void)
{
    int ret;

    if (capture_running) {
        return 0;
    }

    ret = dmic_configure(dmic_dev, &capture_cfg);
    if (ret < 0) {
        return ret;
    }

    ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_START);
    if (ret < 0) {
        return ret;
    }

    capture_running = true;
    return 0;
}

static void capture_stop_if_idle(void)
{
    if (capture_running && !recording && !loopback_active && !streaming) {
        (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
        capture_running = false;
    }
}

static int record_close(void)
{
    int ret = finalize_wav_file(&record_file, record_channels(), capture_rate, record_pcm_size);
    int close_ret = fs_close(&record_file);

    (void)Imu_Log_Close();
    recording = false;
    return (ret < 0) ? ret : close_ret;
}

static int record_start(const char *file_path)
{
    int ret;

    if (recording) {
        return -EBUSY;
    }

    ret = SD_Init();
    if (ret < 0) {
        return ret;
    }

    fs_file_t_init(&record_file);
    ret = fs_open(&record_file, file_path, FS_O_CREATE | FS_O_WRITE | FS_O_TRUNC);
    if (ret < 0) {
        return ret;
    }

    ret = write_wav_header(&record_file, record_channels(), capture_rate, 0U);
    if (ret < 0) {
        (void)fs_close(&record_file);
        return ret;
    }

    record_pcm_size = 0U;
    record_frames = 0U;
    record_blocks_since_sync = 0U;
    record_error = 0;
    /* IMU file next to the WAV; a failure there never stops the audio recording. */
    (void)Imu_Log_Open(file_path, capture_rate, record_channels());
    recording = true;

    ret = capture_start();
    if (ret < 0) {
        (void)record_close();
    }

    return ret;
}

static int record_stop(void)
{
    int ret = record_error;

    if (recording) {
        int close_ret = record_close();

        if (ret == 0) {
            ret = close_ret;
        }
    }

    record_error = 0;
    return ret;
}

static void record_process_block(const int16_t *frames, uint32_t frame_count, int64_t arrived)
{
    const void *data = frames;
    size_t size = (size_t)frame_count * PDM_STEREO_CHANNELS * PDM_BYTES_PER_SAMPLE;
    ssize_t written;

    if (record_mics != PDM_MICS_STEREO) {
        uint32_t ch = (record_mics == PDM_MICS_BODY_ONLY) ? 1U : 0U;

        for (uint32_t frame = 0U; frame < frame_count; ++frame) {
            mono_buffer[frame] = frames[(PDM_STEREO_CHANNELS * frame) + ch];
        }

        data = mono_buffer;
        size = (size_t)frame_count * PDM_BYTES_PER_SAMPLE;
    }

    written = fs_write(&record_file, data, size);
    if ((written < 0) || ((size_t)written != size)) {
        record_error = (written < 0) ? (int)written : -ENOSPC;
        (void)record_close();
        return;
    }

    record_pcm_size += (uint32_t)size;
    record_frames += frame_count;

    /* Clock sync for the IMU file: this many frames were recorded when the block arrived. */
    Imu_Log_Audio_Sync(record_frames, arrived);
    (void)Imu_Log_Service();

    if (++record_blocks_since_sync >= PDM_RECORD_SYNC_BLOCKS) {
        record_blocks_since_sync = 0U;
        (void)fs_sync(&record_file);
    }
}

static int loopback_start(void)
{
    struct i2s_config i2s_cfg = {
        .word_size = PDM_SAMPLE_WIDTH,
        .channels = PDM_STEREO_CHANNELS,
        .format = I2S_FMT_DATA_FORMAT_I2S,
        .frame_clk_freq = capture_rate,
        .block_size = PDM_BLOCK_SIZE(capture_rate, PDM_STEREO_CHANNELS),
        .timeout = PDM_LOOPBACK_TIMEOUT_MS,
        .options = I2S_OPT_FRAME_CLK_MASTER | I2S_OPT_BIT_CLK_MASTER,
        .mem_slab = &loopback_tx_slab,
    };
    int ret;

    if (loopback_active) {
        return 0;
    }

    if (!device_is_ready(loopback_i2s_dev)) {
        return -ENODEV;
    }

    ret = I2s_Tx_Slab_Init(&loopback_tx_slab,
                           PDM_BLOCK_SIZE(PDM_MAX_SAMPLE_RATE, PDM_STEREO_CHANNELS), PDM_BLOCK_COUNT);
    if (ret < 0) {
        return ret;
    }

    ret = i2s_configure(loopback_i2s_dev, I2S_DIR_TX, &i2s_cfg);
    if (ret < 0) {
        return ret;
    }

    loopback_started = false;
    loopback_queued = 0U;
    loopback_active = true;

    ret = capture_start();
    if (ret < 0) {
        loopback_active = false;
    }

    return ret;
}

static void loopback_stop(void)
{
    if (loopback_active && (loopback_started || (loopback_queued > 0U))) {
        (void)i2s_trigger(loopback_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
    }

    loopback_active = false;
}

static void loopback_process_block(const void *block, size_t size)
{
    void *tx_block = NULL;
    int ret = k_mem_slab_alloc(&loopback_tx_slab, &tx_block, K_MSEC(PDM_LOOPBACK_ALLOC_TIMEOUT_MS));

    if (ret < 0) {
        return;
    }

    memcpy(tx_block, block, size);

    ret = i2s_write(loopback_i2s_dev, tx_block, size);
    if (ret < 0) {
        /* Underrun or error: drop the queue and start over with fresh audio. */
        k_mem_slab_free(&loopback_tx_slab, tx_block);
        (void)i2s_trigger(loopback_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
        (void)i2s_trigger(loopback_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_PREPARE);
        loopback_started = false;
        loopback_queued = 0U;
        return;
    }

    if (!loopback_started && (++loopback_queued >= 2U)) {
        if (i2s_trigger(loopback_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_START) == 0) {
            loopback_started = true;
        }
    }
}

static int stream_start(pdm_stream_sink_t sink, uint16_t frames_per_packet)
{
    int ret;

    if ((sink == NULL) || (frames_per_packet == 0U)) {
        return -EINVAL;
    }

    stream_sink = sink;
    stream_frames_per_packet = MIN(frames_per_packet, PDM_STREAM_MAX_FRAMES_PER_PACKET);
    stream_reset();
    streaming = true;

    ret = capture_start();
    if (ret < 0) {
        streaming = false;
    }

    return ret;
}

static int handle_command(const struct pdm_cmd *cmd)
{
    int ret = 0;

    switch (cmd->type) {
    case PDM_CMD_RECORD_START:
        ret = record_start(cmd->path);
        break;
    case PDM_CMD_RECORD_STOP:
        ret = record_stop();
        break;
    case PDM_CMD_LOOPBACK_START:
        ret = loopback_start();
        break;
    case PDM_CMD_LOOPBACK_STOP:
        loopback_stop();
        break;
    case PDM_CMD_STREAM_START:
        ret = stream_start(cmd->sink, cmd->frames_per_packet);
        break;
    case PDM_CMD_STREAM_STOP:
        streaming = false;
        break;
    default:
        ret = -EINVAL;
        break;
    }

    capture_stop_if_idle();
    return ret;
}

static void capture_failed(int error)
{
    if (recording) {
        record_error = error;
        (void)record_close();
    }

    loopback_stop();
    streaming = false;
    (void)dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
    capture_running = false;
}

static void pdm_thread_entry(void *arg1, void *arg2, void *arg3)
{
    ARG_UNUSED(arg1);
    ARG_UNUSED(arg2);
    ARG_UNUSED(arg3);

    while (1) {
        struct pdm_cmd cmd;
        void *block = NULL;
        uint32_t size = 0U;
        int64_t arrived;
        int ret;

        /* Sleep until a command arrives while idle; poll between blocks while capturing. */
        while (k_msgq_get(&pdm_cmd_queue, &cmd, capture_running ? K_NO_WAIT : K_FOREVER) == 0) {
            int result = handle_command(&cmd);

            if (cmd.wait) {
                cmd_result = result;
                k_sem_give(&pdm_cmd_done);
            }
        }

        if (!capture_running) {
            continue;
        }

        ret = dmic_read(dmic_dev, 0, &block, &size, PDM_READ_TIMEOUT_MS);
        arrived = k_uptime_ticks();
        if (ret < 0) {
            capture_failed(ret);
            continue;
        }

        if (streaming) {
            stream_process_block(block, size / (PDM_STEREO_CHANNELS * PDM_BYTES_PER_SAMPLE));
        }

        if (loopback_active) {
            loopback_process_block(block, size);
        }

        if (recording) {
            record_process_block(block, size / (PDM_STEREO_CHANNELS * PDM_BYTES_PER_SAMPLE), arrived);
        }

        k_mem_slab_free(&pdm_mem_slab, block);
    }
}

static int send_command(struct pdm_cmd *cmd)
{
    int ret;

    if (!pdm_initialized) {
        return -ENODEV;
    }

    if (!cmd->wait) {
        return k_msgq_put(&pdm_cmd_queue, cmd, K_NO_WAIT);
    }

    (void)k_mutex_lock(&pdm_api_lock, K_FOREVER);
    k_sem_reset(&pdm_cmd_done);

    ret = k_msgq_put(&pdm_cmd_queue, cmd, K_FOREVER);
    if (ret == 0) {
        (void)k_sem_take(&pdm_cmd_done, K_FOREVER);
        ret = cmd_result;
    }

    k_mutex_unlock(&pdm_api_lock);
    return ret;
}

int PDM_Validate_Sample_Rate(uint32_t sample_rate)
{
    if ((sample_rate == PDM_MIN_SAMPLE_RATE) ||
        (sample_rate == PDM_MAX_SAMPLE_RATE)) {
        return 0;
    }

    return -EINVAL;
}

struct record_scan {
    const char *base;
    size_t base_length;
    uint32_t highest;
};

/* Tracks the highest <base><number> already in the folder (with or without a timestamp). */
static void record_scan_file(const char *name, size_t size, void *context)
{
    struct record_scan *scan = context;
    const char *digits = &name[scan->base_length];

    ARG_UNUSED(size);

    if ((strncasecmp(name, scan->base, scan->base_length) == 0) && isdigit((unsigned char)*digits)) {
        uint32_t number = (uint32_t)strtoul(digits, NULL, 10);

        scan->highest = MAX(scan->highest, number);
    }
}

int PDM_Next_Record_Path(const char *base_name,
                         const struct tm *local_time,
                         char *file_path,
                         size_t file_path_size)
{
    char base[32];
    struct record_scan scan = {
        .base = base,
    };
    size_t base_length;
    int ret;

    if ((base_name == NULL) || (file_path == NULL) || (file_path_size == 0U)) {
        return -EINVAL;
    }

    base_length = strlen(base_name);
    if ((base_length >= 4U) && (strcasecmp(&base_name[base_length - 4U], ".wav") == 0)) {
        base_length -= 4U;
    }

    if ((base_length == 0U) || (base_length >= sizeof(base))) {
        return -EINVAL;
    }

    memcpy(base, base_name, base_length);
    base[base_length] = '\0';
    scan.base_length = base_length;

    ret = SD_Make_Dir(PDM_RECORD_DIR);
    if (ret < 0) {
        return ret;
    }

    /* One folder scan, however many recordings there are. */
    ret = SD_List_Files(PDM_RECORD_DIR, ".wav", record_scan_file, &scan);
    if (ret < 0) {
        return ret;
    }

    for (uint32_t attempt = 0U; attempt < PDM_RECORD_MAX_TRIES; ++attempt) {
        uint32_t number = scan.highest + 1U + attempt;
        struct fs_dirent entry;

        if (local_time != NULL) {
            ret = snprintk(file_path, file_path_size,
                           PDM_RECORD_DIR "/%s%04u_%04d-%02d-%02d_%02d-%02d-%02d.wav",
                           base, number,
                           local_time->tm_year + 1900, local_time->tm_mon + 1, local_time->tm_mday,
                           local_time->tm_hour, local_time->tm_min, local_time->tm_sec);
        } else {
            ret = snprintk(file_path, file_path_size, PDM_RECORD_DIR "/%s%04u.wav", base, number);
        }

        if ((ret < 0) || ((size_t)ret >= file_path_size)) {
            return -ENAMETOOLONG;
        }

        /* Belt and braces: never overwrite, even if the scan missed a file. */
        ret = fs_stat(file_path, &entry);
        if (ret == -ENOENT) {
            return 0;
        }

        if (ret < 0) {
            return ret;
        }
    }

    return -EEXIST;
}

int PDM_Init(uint32_t sample_rate, pdm_mics_t mics)
{
    int ret = PDM_Validate_Sample_Rate(sample_rate);

    if (ret < 0) {
        return ret;
    }

    if (pdm_initialized) {
        return -EALREADY;
    }

    dmic_dev = DEVICE_DT_GET(DT_NODELABEL(pdm0));
    loopback_i2s_dev = DEVICE_DT_GET(DT_ALIAS(i2s_tx));
    if (!device_is_ready(dmic_dev)) {
        return -ENODEV;
    }

    capture_rate = sample_rate;
    record_mics = mics;

    /* Always capture both mics: the stream and loopback are stereo. */
    capture_stream.pcm_width = PDM_SAMPLE_WIDTH;
    capture_stream.pcm_rate = sample_rate;
    capture_stream.block_size = PDM_BLOCK_SIZE(sample_rate, PDM_STEREO_CHANNELS);
    capture_stream.mem_slab = &pdm_mem_slab;

    capture_cfg.io.min_pdm_clk_freq = 1000000;
    capture_cfg.io.max_pdm_clk_freq = 3500000;
    capture_cfg.io.min_pdm_clk_dc = 40;
    capture_cfg.io.max_pdm_clk_dc = 60;
    capture_cfg.streams = &capture_stream;
    capture_cfg.channel.req_num_streams = 1;
    capture_cfg.channel.req_num_chan = PDM_STEREO_CHANNELS;
    capture_cfg.channel.req_chan_map_lo = dmic_build_channel_map(0, 0, PDM_AMBIENT_MIC_CHANNEL) |
                                          dmic_build_channel_map(1, 0, PDM_BODY_MIC_CHANNEL);

    fir_design();

    (void)k_thread_create(&pdm_thread,
                          pdm_thread_stack,
                          K_THREAD_STACK_SIZEOF(pdm_thread_stack),
                          pdm_thread_entry,
                          NULL,
                          NULL,
                          NULL,
                          PDM_THREAD_PRIORITY,
                          0,
                          K_NO_WAIT);

    pdm_initialized = true;
    return 0;
}

int PDM_Record_Start(const char *file_path)
{
    struct pdm_cmd cmd = {
        .type = PDM_CMD_RECORD_START,
        .wait = true,
    };

    if ((file_path == NULL) || (strlen(file_path) >= sizeof(cmd.path))) {
        return -EINVAL;
    }

    (void)strcpy(cmd.path, file_path);
    return send_command(&cmd);
}

int PDM_Record_Stop(void)
{
    struct pdm_cmd cmd = {
        .type = PDM_CMD_RECORD_STOP,
        .wait = true,
    };

    return send_command(&cmd);
}

bool PDM_Is_Recording(void)
{
    return recording;
}

int PDM_Loopback_Start(void)
{
    struct pdm_cmd cmd = {
        .type = PDM_CMD_LOOPBACK_START,
        .wait = true,
    };

    return send_command(&cmd);
}

int PDM_Loopback_Stop(void)
{
    struct pdm_cmd cmd = {
        .type = PDM_CMD_LOOPBACK_STOP,
        .wait = true,
    };

    return send_command(&cmd);
}

bool PDM_Is_Loopback_Active(void)
{
    return loopback_active;
}

/* Stream commands do not wait, so they are safe to call from Bluetooth callbacks. */
int PDM_Stream_Start(pdm_stream_sink_t sink, uint16_t frames_per_packet)
{
    struct pdm_cmd cmd = {
        .type = PDM_CMD_STREAM_START,
        .wait = false,
        .sink = sink,
        .frames_per_packet = frames_per_packet,
    };

    return send_command(&cmd);
}

int PDM_Stream_Stop(void)
{
    struct pdm_cmd cmd = {
        .type = PDM_CMD_STREAM_STOP,
        .wait = false,
    };

    return send_command(&cmd);
}

bool PDM_Is_Streaming(void)
{
    return streaming;
}

uint32_t PDM_Capture_Sample_Rate(void)
{
    return capture_rate;
}
