#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <zephyr/device.h>
#include <zephyr/drivers/i2s.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/util.h>

#include "i2s_tx_mem.h"
#include "phone_stream.h"

#define PHONE_CHANNELS 2U
#define PHONE_WORD_SIZE 16U
#define PHONE_BLOCK_SIZE (PHONE_STREAM_MAX_FRAMES * PHONE_CHANNELS * sizeof(int16_t))
#define PHONE_I2S_BLOCK_COUNT 4U
#define PHONE_PACKET_MAX (PHONE_STREAM_HEADER_SIZE + PHONE_STREAM_MAX_FRAMES)
#define PHONE_PREFILL_PACKETS 8U     /* ~240 ms buffered before the DAC starts */
#define PHONE_START_TIMEOUT_MS 5000  /* give up if the phone never starts sending */
#define PHONE_PACKET_WAIT_MS 40      /* a little over one packet of audio */
#define PHONE_CREDIT_BATCH 4U
#define PHONE_I2S_TIMEOUT_MS 1000
#define PHONE_POLL_MS 10

struct phone_packet {
    uint16_t length;
    uint8_t data[PHONE_PACKET_MAX];
};

K_MSGQ_DEFINE(phone_queue, sizeof(struct phone_packet), PHONE_STREAM_QUEUE_DEPTH, 4);
/* On the I2S output memory shared with loopback and playback (i2s_tx_mem.c). */
static struct k_mem_slab phone_tx_slab;
BUILD_ASSERT(PHONE_BLOCK_SIZE * PHONE_I2S_BLOCK_COUNT <= I2S_TX_MEM_BYTES);

static const struct device *phone_i2s_dev = DEVICE_DT_GET(DT_ALIAS(i2s_tx));
static volatile bool accepting;
static volatile bool active;
static volatile bool ended;

/* IMA ADPCM */
static const int16_t adpcm_step_table[89] = {
    7,     8,     9,     10,    11,    12,    13,    14,    16,    17,    19,    21,    23,
    25,    28,    31,    34,    37,    41,    45,    50,    55,    60,    66,    73,    80,
    88,    97,    107,   118,   130,   143,   157,   173,   190,   209,   230,   253,   279,
    307,   337,   371,   408,   449,   494,   544,   598,   658,   724,   796,   876,   963,
    1060,  1166,  1282,  1411,  1552,  1707,  1878,  2066,  2272,  2499,  2749,  3024,  3327,
    3660,  4026,  4428,  4871,  5358,  5894,  6484,  7132,  7845,  8630,  9493,  10442, 11487,
    12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
};

static const int8_t adpcm_index_table[16] = {
    -1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8,
};

struct adpcm_state {
    int32_t predictor;
    int32_t index;
};

static int16_t adpcm_decode(struct adpcm_state *state, uint8_t code)
{
    int32_t step = adpcm_step_table[state->index];
    int32_t diff = step >> 3;

    if (code & 4U) {
        diff += step;
    }
    if (code & 2U) {
        diff += step >> 1;
    }
    if (code & 1U) {
        diff += step >> 2;
    }

    state->predictor += (code & 8U) ? -diff : diff;
    state->predictor = CLAMP(state->predictor, INT16_MIN, INT16_MAX);
    state->index = CLAMP(state->index + adpcm_index_table[code & 0x0FU], 0, 88);

    return (int16_t)state->predictor;
}

/* Decodes one packet into a stereo I2S block; returns the number of frames. */
static uint32_t decode_packet(const struct phone_packet *packet, int16_t *block)
{
    struct adpcm_state left = {
        .predictor = (int16_t)sys_get_le16(&packet->data[2]),
        .index = CLAMP(packet->data[4], 0, 88),
    };
    struct adpcm_state right = {
        .predictor = (int16_t)sys_get_le16(&packet->data[5]),
        .index = CLAMP(packet->data[7], 0, 88),
    };
    uint32_t frames = MIN(packet->length - PHONE_STREAM_HEADER_SIZE, PHONE_STREAM_MAX_FRAMES);

    for (uint32_t i = 0U; i < frames; ++i) {
        uint8_t byte = packet->data[PHONE_STREAM_HEADER_SIZE + i];

        block[2U * i] = adpcm_decode(&left, byte & 0x0FU);
        block[(2U * i) + 1U] = adpcm_decode(&right, byte >> 4);
    }

    return frames;
}

void Phone_Stream_Prepare(void)
{
    k_msgq_purge(&phone_queue);
    ended = false;
    accepting = true;
}

void Phone_Stream_Push(const uint8_t *data, uint16_t length)
{
    struct phone_packet packet;

    if (!accepting || (length <= PHONE_STREAM_HEADER_SIZE) || (length > PHONE_PACKET_MAX)) {
        return;
    }

    packet.length = length;
    memcpy(packet.data, data, length);

    /* The phone only sends with credits, so this only fails if it breaks the rules. */
    (void)k_msgq_put(&phone_queue, &packet, K_NO_WAIT);
}

void Phone_Stream_End(void)
{
    ended = true;
}

bool Phone_Stream_Is_Active(void)
{
    return active;
}

static int i2s_configure_phone(void)
{
    struct i2s_config cfg = {
        .word_size = PHONE_WORD_SIZE,
        .channels = PHONE_CHANNELS,
        .format = I2S_FMT_DATA_FORMAT_I2S,
        .frame_clk_freq = PHONE_STREAM_SAMPLE_RATE,
        .block_size = PHONE_BLOCK_SIZE,
        .timeout = PHONE_I2S_TIMEOUT_MS,
        .options = I2S_OPT_FRAME_CLK_MASTER | I2S_OPT_BIT_CLK_MASTER,
        .mem_slab = &phone_tx_slab,
    };

    if (!device_is_ready(phone_i2s_dev)) {
        return -ENODEV;
    }

    int ret = I2s_Tx_Slab_Init(&phone_tx_slab, PHONE_BLOCK_SIZE, PHONE_I2S_BLOCK_COUNT);

    if (ret < 0) {
        return ret;
    }
    return i2s_configure(phone_i2s_dev, I2S_DIR_TX, &cfg);
}

static bool wait_for_prefill(phone_stream_stop_cb_t stop_cb, void *stop_context)
{
    int64_t deadline = k_uptime_get() + PHONE_START_TIMEOUT_MS;

    while (k_msgq_num_used_get(&phone_queue) < PHONE_PREFILL_PACKETS) {
        if (ended && (k_msgq_num_used_get(&phone_queue) > 0U)) {
            return true; /* a clip shorter than the prefill */
        }

        if (((stop_cb != NULL) && stop_cb(stop_context)) || (k_uptime_get() > deadline)) {
            return false;
        }

        k_sleep(K_MSEC(PHONE_POLL_MS));
    }

    return true;
}

int Phone_Stream_Run(phone_stream_stop_cb_t stop_cb,
                     void *stop_context,
                     phone_stream_credit_cb_t credit_cb)
{
    uint32_t queued_blocks = 0U;
    uint32_t pending_credits = 0U;
    uint16_t underruns = 0U;
    bool started = false;
    bool stopped = false;
    int ret = i2s_configure_phone();

    if (ret < 0) {
        accepting = false;
        return ret;
    }

    active = true;

    if (!wait_for_prefill(stop_cb, stop_context)) {
        accepting = false;
        active = false;
        return ended ? 0 : -ETIMEDOUT;
    }

    while (1) {
        struct phone_packet packet;
        void *block = NULL;
        bool have_packet;

        if ((stop_cb != NULL) && stop_cb(stop_context)) {
            stopped = true;
            break;
        }

        have_packet = (k_msgq_get(&phone_queue, &packet, K_MSEC(PHONE_PACKET_WAIT_MS)) == 0);
        if (!have_packet && ended) {
            break; /* played everything the phone sent */
        }

        ret = k_mem_slab_alloc(&phone_tx_slab, &block, K_MSEC(PHONE_I2S_TIMEOUT_MS));
        if (ret < 0) {
            break;
        }

        memset(block, 0, PHONE_BLOCK_SIZE);
        if (have_packet) {
            (void)decode_packet(&packet, block);
            pending_credits++;
        } else {
            /* Radio stall: keep the DAC fed with silence rather than glitching. */
            underruns++;
        }

        ret = i2s_write(phone_i2s_dev, block, PHONE_BLOCK_SIZE);
        if (ret < 0) {
            k_mem_slab_free(&phone_tx_slab, block);
            break;
        }

        if (!started && (++queued_blocks >= 2U)) {
            ret = i2s_trigger(phone_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_START);
            if (ret < 0) {
                break;
            }
            started = true;
        }

        if ((credit_cb != NULL) && (pending_credits >= PHONE_CREDIT_BATCH)) {
            credit_cb((uint16_t)pending_credits, underruns);
            pending_credits = 0U;
        }
    }

    accepting = false;
    k_msgq_purge(&phone_queue);

    if (started || (queued_blocks > 0U)) {
        if (stopped || (ret < 0)) {
            (void)i2s_trigger(phone_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DROP);
        } else {
            if (!started) {
                (void)i2s_trigger(phone_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_START);
            }
            (void)i2s_trigger(phone_i2s_dev, I2S_DIR_TX, I2S_TRIGGER_DRAIN);
            /* Let the queued blocks finish before another mode reconfigures I2S. */
            k_sleep(K_MSEC(PHONE_I2S_BLOCK_COUNT * 30U + 20U));
        }
    }

    if (credit_cb != NULL) {
        credit_cb(0U, underruns); /* final underrun count */
    }

    active = false;
    return (ret < 0) ? ret : 0;
}
