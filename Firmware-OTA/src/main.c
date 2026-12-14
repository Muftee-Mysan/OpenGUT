/*
 * OpenGUT firmware: controlled from the phone app over Bluetooth.
 *
 *   Recording    both mics -> WAV on the SD card (16 kHz stereo)
 *   Live audio   both mics -> the app (4 kHz stereo)
 * The two are independent: either, both or neither can be on. The mics run
 * while at least one is on. The app can also list the recordings on the
 * card and copy one to the phone (file_service.c), and sets the clock used
 * to name the files (dev_clock.c).
 *
 * There are no buttons. A recording keeps going if the phone disconnects;
 * live audio stops when the phone disconnects.
 *
 * Live analysis (only while recording, when the app turns it on): the
 * bowel-sound classifier (bs_classify.c, signal features, no ML) runs on
 * its own low-priority thread, fed through a small queue. It can never hold
 * up the recording or live audio: when it falls behind, blocks are skipped
 * for the analysis only. Each event goes to the app on the Events
 * characteristic (see ble_audio.h). Finished recordings are analysed from
 * the SD card instead (file_service.c).
 *
 * LED 1:  slow blink = idle, fast blink = live audio, on = recording.
 *
 * Firmware updates: see ota.c. A new image confirms itself after the
 * start-up self-test below (BLE up, both mics deliver audio).
 */

#include <errno.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/logging/log.h>
#include <mdk/nrf52840.h>

#include "audio_capture.h"
#include "ble_app.h"
#include "ble_audio.h"
#include "bs_classify.h"
#include "dev_clock.h"
#include "ota.h"
#include "sd_recorder.h"
#include "stream_dsp.h"

LOG_MODULE_REGISTER(app, LOG_LEVEL_INF);

/* Start-up self-test: this many blocks from the mics (10 x 60 ms). */
#define SELFTEST_BLOCKS     10
#define BLOCK_TIMEOUT_MS    500

/* ---- VDD = 3.0 V from REG0 (OpenGUT PCB runs from the battery) --------- */

#define VDD_OUTPUT_TARGET (UICR_REGOUT0_VOUT_3V0 << UICR_REGOUT0_VOUT_Pos)

static void nvmc_wait_ready(void)
{
    while (NRF_NVMC->READY == NVMC_READY_READY_Busy) {
    }
}

static int configure_vdd_output_3v0(void)
{
    uint32_t regout0 = NRF_UICR->REGOUT0;
    uint32_t current_vdd = regout0 & UICR_REGOUT0_VOUT_Msk;

    if (current_vdd == VDD_OUTPUT_TARGET) {
        return 0;
    }

    /* UICR bits can only go from 1 to 0 without erasing the whole page. */
    if ((current_vdd & VDD_OUTPUT_TARGET) != VDD_OUTPUT_TARGET) {
        return -ENOTSUP;
    }

    nvmc_wait_ready();
    NRF_NVMC->CONFIG = NVMC_CONFIG_WEN_Wen << NVMC_CONFIG_WEN_Pos;
    nvmc_wait_ready();

    NRF_UICR->REGOUT0 = (regout0 & ~UICR_REGOUT0_VOUT_Msk) | VDD_OUTPUT_TARGET;
    nvmc_wait_ready();

    NRF_NVMC->CONFIG = NVMC_CONFIG_WEN_Ren << NVMC_CONFIG_WEN_Pos;
    nvmc_wait_ready();

    NVIC_SystemReset();     /* the new voltage applies after a reset */
    return 0;
}

/* ---- LED ------------------------------------------------------------------ */

static const struct gpio_dt_spec led = GPIO_DT_SPEC_GET(DT_ALIAS(led0), gpios);

static void led_timer_fn(struct k_timer *timer)
{
    ARG_UNUSED(timer);
    gpio_pin_toggle_dt(&led);
}
K_TIMER_DEFINE(led_timer, led_timer_fn, NULL);

enum dev_led { DEV_LED_IDLE, DEV_LED_STREAMING, DEV_LED_RECORDING };

static void led_show_state(enum dev_led state)
{
    if (!gpio_is_ready_dt(&led)) {
        return;
    }
    k_timer_stop(&led_timer);

    switch (state) {
    case DEV_LED_RECORDING:
        gpio_pin_set_dt(&led, 1);
        break;
    case DEV_LED_STREAMING:
        k_timer_start(&led_timer, K_MSEC(150), K_MSEC(150));
        break;
    default:
        k_timer_start(&led_timer, K_MSEC(1000), K_MSEC(1000));
        break;
    }
}

/* ---- State ----------------------------------------------------------------- */

/* Recording and live audio are independent; the mics run while either is on. */
static bool recording;
static bool streaming;
static struct decimator decim;
static uint16_t stream_frame;

static bool live_analysis;

static uint8_t flags(void)
{
    return (recording ? STATUS_RECORDING : 0) | (streaming ? STATUS_STREAMING : 0) |
           (live_analysis ? STATUS_ANALYSING : 0);
}

static void publish(int result)
{
    ble_audio_set_status(flags(), result);
    led_show_state(recording ? DEV_LED_RECORDING
                             : (streaming ? DEV_LED_STREAMING : DEV_LED_IDLE));
}

/* ---- Live analysis (bs_classify.c on its own thread) ------------------------ */

/* ~180 ms of audio waiting for the analysis thread (11.5 KB). */
K_MSGQ_DEFINE(bs_q, sizeof(struct audio_block), 3, 4);
static atomic_t bs_flush_req;       /* set: finish, report the last event */

static uint8_t bs_session;
static uint32_t bs_seq;
static uint16_t bs_kept[BS_TYPE_COUNT];
static uint32_t bs_samples;         /* analysed this session (analysis thread) */
static uint32_t bs_base_ms;         /* recording time when analysis started */
static atomic_t bs_skipped;         /* blocks the analysis had no room for */
static uint32_t rec_blocks;         /* blocks recorded so far */

/* Analysis thread: events with times from the start of the recording. */
static void on_bs_event(const struct bs_event *ev, void *user)
{
    ARG_UNUSED(user);
    struct bs_event e = *ev;
    uint8_t m[BS_MSG_LEN];

    /* skipped blocks (analysis too slow) still count as recording time */
    uint32_t skipped_ms = (uint32_t)atomic_get(&bs_skipped) * AUDIO_BLOCK_FRAMES * 1000U / BS_SAMPLE_RATE;

    e.start_ms += bs_base_ms + skipped_ms;
    if (e.reject == BS_KEPT && e.type < BS_TYPE_COUNT) {
        bs_kept[e.type]++;
    }
    bs_pack_event(m, &e, bs_session, ++bs_seq,
                  bs_base_ms + skipped_ms + (uint32_t)((uint64_t)bs_samples * 1000U / BS_SAMPLE_RATE),
                  bs_kept);
    ble_audio_send_event(m);

    if (e.reject == BS_KEPT) {
        LOG_INF("BS %s at %u ms, %u ms, %u pulse(s)", bs_type_name(e.type),
                e.start_ms, e.duration_ms, e.n_pulses);
    }
}

static void bs_thread_fn(void *a, void *b, void *c)
{
    ARG_UNUSED(a);
    ARG_UNUSED(b);
    ARG_UNUSED(c);

    static struct audio_block blk;

    while (1) {
        if (k_msgq_get(&bs_q, &blk, K_MSEC(50)) == 0) {
            bs_process(blk.s, AUDIO_BLOCK_FRAMES);
            bs_samples += AUDIO_BLOCK_FRAMES;
            continue;
        }
        /* queue empty: finish if asked to */
        if (atomic_cas(&bs_flush_req, 1, 0)) {
            bs_flush();
            bs_release(BS_OWNER_LIVE);
            LOG_INF("Live analysis off (%d blocks skipped)", (int)atomic_get(&bs_skipped));
        }
    }
}

/* Lowest priority of the app's threads: recording, live audio and the
 * file service always come first. */
K_THREAD_DEFINE(bs_tid, 3072, bs_thread_fn, NULL, NULL, NULL, 10, 0, 0);

static int live_analysis_start(void)
{
    if (live_analysis) {
        return 0;
    }
    if (!recording) {
        return -EPERM;              /* only while recording */
    }
    if (!bs_claim(BS_OWNER_LIVE)) {
        return -EBUSY;              /* a file analysis, or the last one finishing */
    }
    if (++bs_session == 0) {
        bs_session = 1;             /* 0 is used for file analysis */
    }
    bs_seq = 0;
    bs_samples = 0;
    atomic_set(&bs_skipped, 0);
    memset(bs_kept, 0, sizeof(bs_kept));
    bs_base_ms = (uint32_t)((uint64_t)rec_blocks * AUDIO_BLOCK_FRAMES * 1000U / BS_SAMPLE_RATE);
    k_msgq_purge(&bs_q);
    bs_reset(NULL, on_bs_event, NULL);
    live_analysis = true;
    LOG_INF("Live analysis on at %u ms", bs_base_ms);
    return 0;
}

static void live_analysis_stop(void)
{
    if (!live_analysis) {
        return;
    }
    live_analysis = false;          /* no more blocks; the thread finishes */
    atomic_set(&bs_flush_req, 1);
}

/* ---- Microphones -------------------------------------------------------------- */

/* Mics on when the first of recording / live audio starts. */
static int mics_needed(void)
{
    if (recording || streaming) {
        return 0;                   /* already running */
    }
    return audio_capture_start();
}

/* Mics off (also after an error). */
static void mics_off(void)
{
    live_analysis_stop();
    audio_capture_stop();
}

/* Mics off when neither is on any more. */
static void mics_release(void)
{
    if (!recording && !streaming) {
        mics_off();
    }
}

/* Name of the file being recorded, for the REC_START response. */
static char rec_name[64];

static int start_recording(void)
{
    if (recording) {
        return 0;
    }
    int err = sd_recorder_start(rec_name, sizeof(rec_name));

    if (err) {
        return err;                 /* no card, card full, ... */
    }
    err = mics_needed();
    if (err) {
        sd_recorder_stop(NULL);
        return err;
    }
    recording = true;
    rec_blocks = 0;
    ble_audio_set_recording_since(k_uptime_get());
    LOG_INF("Recording %s", rec_name);
    return 0;
}

static int stop_recording(void)
{
    if (!recording) {
        return 0;
    }

    uint8_t reply[4];
    uint32_t bytes = 0;
    int err = sd_recorder_stop(&bytes);

    live_analysis_stop();           /* the analysis belongs to the recording */
    recording = false;
    ble_audio_set_recording_since(0);
    mics_release();
    sys_put_le32(bytes, reply);
    ble_audio_respond(OP_REC_STOP, err, reply, sizeof(reply));
    LOG_INF("Recording stopped (%d)", err);
    return err;
}

static int start_streaming(void)
{
    if (streaming) {
        return 0;
    }

    int err = mics_needed();

    if (err) {
        return err;
    }
    decimator_reset(&decim);
    stream_frame = 0;
    ble_audio_reset_counters();
    streaming = true;
    LOG_INF("Live audio on");
    return 0;
}

static void stop_streaming(void)
{
    if (!streaming) {
        return;
    }
    streaming = false;
    mics_release();
    LOG_INF("Live audio off");
}

static void handle_command(const struct ble_cmd *cmd)
{
    int err = 0;
    uint8_t op = cmd->data[0];

    switch (op) {
    case OP_REC_START:
        err = start_recording();
        /* Status first (the app starts its session log from it), then the
         * file name, which the app adds to that session. */
        publish(err);
        ble_audio_respond(op, err, rec_name, err ? 0 : strlen(rec_name));
        return;

    case OP_REC_STOP:
        err = stop_recording();
        break;

    case OP_STREAM_START:
        err = start_streaming();
        ble_audio_respond(op, err, NULL, 0);
        break;

    case OP_STREAM_STOP:
        stop_streaming();
        ble_audio_respond(op, 0, NULL, 0);
        break;

    case OP_LIVE_ANALYSIS:
        if (cmd->len >= 2 && cmd->data[1]) {
            err = live_analysis_start();
        } else {
            live_analysis_stop();
        }
        ble_audio_respond(op, err, NULL, 0);
        break;

    case OP_SET_TIME:
        if (cmd->len >= 11) {
            int64_t unix_s = (int64_t)sys_get_le64(&cmd->data[1]);
            int16_t offset = (int16_t)sys_get_le16(&cmd->data[9]);

            dev_clock_set(unix_s, offset);
        } else {
            err = -EINVAL;
        }
        ble_audio_respond(op, err, NULL, 0);
        break;

    default:
        err = -EINVAL;
        break;
    }
    publish(err);
}

/* One block from the mics: SD card and / or live audio. */
static void process_block(const struct audio_block *blk)
{
    static struct stream_block out;

    /* live analysis: hand the block over, never wait for it */
    if (live_analysis && k_msgq_put(&bs_q, blk, K_NO_WAIT) != 0) {
        atomic_inc(&bs_skipped);
    }

    if (recording) {
        int err = sd_recorder_write(blk);

        rec_blocks++;

        if (err) {
            /* Card removed or full: end the file, tell the app why. */
            sd_recorder_stop(NULL);
            live_analysis_stop();
            recording = false;
            ble_audio_set_recording_since(0);
            mics_release();
            publish(err);
        }
    }

    if (!streaming) {
        return;
    }

    /* The frame index advances even when a block isn't sent, so the app
     * sees the gap and keeps its timeline right. */
    uint16_t first = stream_frame;

    stream_frame += STREAM_BLOCK_FRAMES;

    if (!ble_audio_listening()) {
        return;
    }
    decimate(&decim, blk->s, AUDIO_BLOCK_FRAMES, out.s);
    out.first_frame = first;
    (void)ble_audio_send(&out);   /* a full queue is counted as dropped */
}

/* ---- Start-up -------------------------------------------------------------- */

/* Mics on for a moment: a new firmware is only kept if this works. */
static int self_test(void)
{
    static struct audio_block blk;
    int err = audio_capture_start();

    for (int i = 0; err == 0 && i < SELFTEST_BLOCKS; i++) {
        err = audio_capture_get_block(&blk, BLOCK_TIMEOUT_MS);
    }
    audio_capture_stop();
    return err;
}

int main(void)
{
    static struct audio_block blk;
    int err;

#if defined(CONFIG_BOARD_NRF52840DK)      /* OpenGUT PCB builds only */
    err = configure_vdd_output_3v0();
    if (err) {
        /* Keep going: BLE and OTA must stay available to fix it. */
        LOG_ERR("Could not set VDD to 3.0 V: %d", err);
    }
#endif

    if (gpio_is_ready_dt(&led)) {
        gpio_pin_configure_dt(&led, GPIO_OUTPUT_INACTIVE);
    } else {
        LOG_ERR("LED GPIO not ready");
    }

    /* BLE first: OTA keeps working even if audio fails to start. */
    err = ble_app_init();
    if (err) {
        LOG_ERR("BLE init failed: %d", err);
        ota_reject();   /* on a fresh update: roll back (no BLE = no OTA) */
        return err;
    }

    err = ota_init();
    if (err) {
        LOG_WRN("OTA init failed: %d", err);
    }

    err = audio_capture_init();
    if (err == 0) {
        err = self_test();
    }
    if (err) {
        LOG_ERR("Microphones failed (%d); BLE/OTA still running", err);
        ota_reject();   /* on a fresh update: roll back */
    } else {
        LOG_INF("Audio source: %s", audio_capture_source());
        ota_mark_healthy();
    }

    publish(err);

    while (1) {
        struct ble_cmd cmd;

        if (!recording && !streaming) {
            /* Mics off: nothing to do until the app sends a command. */
            if (ble_audio_get_command(&cmd, K_FOREVER) == 0) {
                handle_command(&cmd);
            }
            continue;
        }

        while (ble_audio_get_command(&cmd, K_NO_WAIT) == 0) {
            handle_command(&cmd);
        }

        /* Live audio with nobody connected has no purpose. A recording
         * carries on without the phone. */
        if (streaming && ble_app_get_conn() == NULL) {
            LOG_INF("Phone disconnected, live audio off");
            stop_streaming();
            publish(0);
        }
        if (!recording && !streaming) {
            continue;
        }

        err = audio_capture_get_block(&blk, BLOCK_TIMEOUT_MS);
        if (err == -EAGAIN) {
            LOG_WRN("No audio from the microphones");
            continue;
        }
        if (err) {
            LOG_ERR("Microphones failed: %d", err);
            if (recording) {
                sd_recorder_stop(NULL);
                recording = false;
                ble_audio_set_recording_since(0);
            }
            streaming = false;
            mics_off();
            publish(err);
            continue;
        }
        process_block(&blk);
    }

    return 0;
}
