/*
 * OpenGUT GATT service (see ble_audio.h for the characteristics and the
 * protocol). A dedicated thread splits each queued live-audio block into
 * MTU-sized notifications. The service and thread are defined statically,
 * so there is no init call.
 */

#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/util.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/logging/log.h>

#include "ble_app.h"
#include "ble_audio.h"
#include "dev_clock.h"
#include "ota.h"

LOG_MODULE_REGISTER(ble_audio, LOG_LEVEL_INF);

/* ~2.9 s of buffering (48 x 60 ms, ~46 KB of RAM). Rides out the pauses
 * the phone sometimes makes in the Bluetooth link (link setup after
 * connecting, Wi-Fi sharing the radio) without dropping audio; the link
 * has about twice the bandwidth 4 kHz needs, so the queue drains again
 * quickly afterwards. The live view can lag by up to that much meanwhile. */
#define QUEUE_DEPTH        40
#define MAX_PAYLOAD        240     /* audio bytes per notification */
#define FRAME_BYTES        (STREAM_CHANNELS * 2)
#define STREAM_BLOCK_BYTES (STREAM_BLOCK_FRAMES * FRAME_BYTES)
#define ATT_OVERHEAD       3

static struct bt_uuid_128 audio_service_uuid = BT_UUID_INIT_128(BT_UUID_AUDIO_SERVICE_VAL);
static struct bt_uuid_128 audio_char_uuid    = BT_UUID_INIT_128(BT_UUID_AUDIO_CHAR_VAL);
static struct bt_uuid_128 format_char_uuid   = BT_UUID_INIT_128(BT_UUID_AUDIO_FORMAT_VAL);
static struct bt_uuid_128 status_char_uuid   = BT_UUID_INIT_128(BT_UUID_AUDIO_STATUS_VAL);
static struct bt_uuid_128 control_char_uuid  = BT_UUID_INIT_128(BT_UUID_AUDIO_CONTROL_VAL);
static struct bt_uuid_128 response_char_uuid = BT_UUID_INIT_128(BT_UUID_AUDIO_RESPONSE_VAL);
static struct bt_uuid_128 events_char_uuid   = BT_UUID_INIT_128(BT_UUID_AUDIO_EVENTS_VAL);

K_MSGQ_DEFINE(pcm_q, sizeof(struct stream_block), QUEUE_DEPTH, 4);
K_MSGQ_DEFINE(cmd_q, sizeof(struct ble_cmd), 8, 1);
K_MSGQ_DEFINE(file_q, sizeof(struct ble_cmd), 4, 1);
K_MUTEX_DEFINE(response_lock);

static volatile bool audio_notify_enabled;
static volatile bool status_notify_enabled;
static volatile bool response_notify_enabled;
static volatile bool events_notify_enabled;

/* Last bowel-sound event message (read by the app after connecting). */
static uint8_t last_event[BS_MSG_LEN];
static atomic_t cancel_read;

/* Status (see ble_audio.h). */
#define STATUS_LEN 14
static uint8_t status_flags;
static uint8_t status_result;
static bool transfer_active;
static int64_t recording_since_ms;
static atomic_t frames_sent;
static atomic_t frames_dropped;

/* While the mics are on, the status goes to the app once a second. */
#define STATUS_PERIOD_MS 1000
static struct k_work_delayable status_work;

/* Format: rate, channels, bits, packet version 3, codec 0, protocol. */
static uint8_t format_value[9];

/* Achieved notification rate, logged once a second while sending. */
static uint32_t notify_count;
static int64_t rate_window_start;

/* ---- Status ---------------------------------------------------------------- */

static uint8_t current_flags(void)
{
    uint8_t f = status_flags;

    if (transfer_active) {
        f |= STATUS_TRANSFER;
    }
    if (dev_clock_is_set()) {
        f |= STATUS_CLOCK_SET;
    }
    return f;
}

static void fill_status(uint8_t v[STATUS_LEN])
{
    int64_t since = recording_since_ms;
    uint32_t rec_s = since ? (uint32_t)((k_uptime_get() - since) / 1000) : 0;

    v[0] = current_flags();
    v[1] = status_result;
    sys_put_le32((uint32_t)atomic_get(&frames_sent), &v[2]);
    sys_put_le32((uint32_t)atomic_get(&frames_dropped), &v[6]);
    sys_put_le32(rec_s, &v[10]);
}

/* ---- GATT callbacks ------------------------------------------------------ */

static void audio_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);
    bool enable = (value == BT_GATT_CCC_NOTIFY);

    if (enable) {
        k_msgq_purge(&pcm_q);
    }
    audio_notify_enabled = enable;
    LOG_INF("Audio notifications %s", enable ? "on" : "off");
}

static void status_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);
    status_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

static void response_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);
    response_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

static void events_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);
    events_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

static ssize_t read_events(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                           void *buf, uint16_t len, uint16_t offset)
{
    return bt_gatt_attr_read(conn, attr, buf, len, offset,
                             last_event, sizeof(last_event));
}

static ssize_t read_format(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                           void *buf, uint16_t len, uint16_t offset)
{
    return bt_gatt_attr_read(conn, attr, buf, len, offset,
                             format_value, sizeof(format_value));
}

static ssize_t read_status(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                           void *buf, uint16_t len, uint16_t offset)
{
    uint8_t v[STATUS_LEN];

    fill_status(v);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, v, sizeof(v));
}

static ssize_t write_control(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                             const void *buf, uint16_t len, uint16_t offset,
                             uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);

    if (offset != 0) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }
    if (len < 1 || len > CMD_MAX_LEN) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    struct ble_cmd cmd = { .len = (uint8_t)len };

    memcpy(cmd.data, buf, len);

    switch (cmd.data[0]) {
    case OP_CANCEL_READ:
        /* Must reach the file thread while it is busy sending. */
        atomic_set(&cancel_read, 1);
        return len;

    case OP_LIST_FILES:
    case OP_READ_FILE:
    case OP_ANALYZE_FILE:
        /* SD card work runs on the file service thread. */
        if (k_msgq_put(&file_q, &cmd, K_NO_WAIT) != 0) {
            return BT_GATT_ERR(BT_ATT_ERR_PREPARE_QUEUE_FULL);
        }
        return len;

    case OP_REC_START:
    case OP_REC_STOP:
    case OP_STREAM_START:
    case OP_STREAM_STOP:
    case OP_LIVE_ANALYSIS:
    case OP_SET_TIME:
        /* Handled by the main loop; never block the Bluetooth thread. */
        if (k_msgq_put(&cmd_q, &cmd, K_NO_WAIT) != 0) {
            return BT_GATT_ERR(BT_ATT_ERR_PREPARE_QUEUE_FULL);
        }
        return len;

    default:
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    }
}

/*
 * Attribute indexes (used for notifications):
 *   [0] service
 *   [1] audio decl     [2] audio value     [3] audio CCC
 *   [4] format decl    [5] format value
 *   [6] status decl    [7] status value    [8] status CCC
 *   [9] control decl   [10] control value
 *   [11] response decl [12] response value [13] response CCC
 *   [14] events decl   [15] events value   [16] events CCC
 */
#define ATTR_AUDIO     2
#define ATTR_STATUS    7
#define ATTR_RESPONSE  12
#define ATTR_EVENTS    15

BT_GATT_SERVICE_DEFINE(audio_svc,
    BT_GATT_PRIMARY_SERVICE(&audio_service_uuid),

    BT_GATT_CHARACTERISTIC(&audio_char_uuid.uuid, BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(audio_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),

    BT_GATT_CHARACTERISTIC(&format_char_uuid.uuid, BT_GATT_CHRC_READ,
                           BT_GATT_PERM_READ, read_format, NULL, NULL),

    BT_GATT_CHARACTERISTIC(&status_char_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ, read_status, NULL, NULL),
    BT_GATT_CCC(status_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),

    BT_GATT_CHARACTERISTIC(&control_char_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
                           BT_GATT_PERM_WRITE, NULL, write_control, NULL),

    BT_GATT_CHARACTERISTIC(&response_char_uuid.uuid, BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(response_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),

    BT_GATT_CHARACTERISTIC(&events_char_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ, read_events, NULL, NULL),
    BT_GATT_CCC(events_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
);

static void audio_disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(reason);
    audio_notify_enabled = false;
    status_notify_enabled = false;
    response_notify_enabled = false;
    events_notify_enabled = false;
    atomic_set(&cancel_read, 1);   /* stop any file transfer */
}

BT_CONN_CB_DEFINE(audio_conn_callbacks) = {
    .disconnected = audio_disconnected,
};

static void notify_status(void)
{
    struct bt_conn *conn = ble_app_get_conn();

    if (conn && status_notify_enabled) {
        uint8_t v[STATUS_LEN];

        fill_status(v);
        int err = bt_gatt_notify(conn, &audio_svc.attrs[ATTR_STATUS], v, sizeof(v));

        if (err) {
            LOG_WRN("Status notify failed: %d", err);
        }
    }
}

static bool status_running(void)
{
    return (status_flags & (STATUS_RECORDING | STATUS_STREAMING)) || transfer_active;
}

static void status_work_fn(struct k_work *work)
{
    ARG_UNUSED(work);

    if (status_running()) {
        notify_status();
        k_work_reschedule(&status_work, K_MSEC(STATUS_PERIOD_MS));
    }
}

static int ble_audio_sys_init(void)
{
    k_work_init_delayable(&status_work, status_work_fn);

    sys_put_le32(STREAM_RATE_HZ, &format_value[0]);
    format_value[4] = STREAM_CHANNELS;
    format_value[5] = 16;               /* bits */
    format_value[6] = 3;                /* packet version: frame index header */
    format_value[7] = 0;                /* codec: raw PCM */
    format_value[8] = PROTOCOL_VERSION;
    return 0;
}
SYS_INIT(ble_audio_sys_init, APPLICATION, 0);

/* ---- Live audio ------------------------------------------------------------ */

bool ble_audio_listening(void)
{
    return audio_notify_enabled && (ble_app_get_conn() != NULL) && !ota_busy();
}

int ble_audio_send(const struct stream_block *blk)
{
    if (!ble_audio_listening()) {
        return -ENOTCONN;
    }
    if (k_msgq_put(&pcm_q, blk, K_NO_WAIT) != 0) {
        atomic_add(&frames_dropped, STREAM_BLOCK_FRAMES);   /* link behind */
        return -ENOMEM;
    }
    return 0;
}

void ble_audio_reset_counters(void)
{
    atomic_set(&frames_sent, 0);
    atomic_set(&frames_dropped, 0);
}

/* ---- Commands and responses ------------------------------------------------ */

int ble_audio_get_command(struct ble_cmd *cmd, k_timeout_t timeout)
{
    return k_msgq_get(&cmd_q, cmd, timeout) == 0 ? 0 : -EAGAIN;
}

int ble_audio_get_file_command(struct ble_cmd *cmd, k_timeout_t timeout)
{
    return k_msgq_get(&file_q, cmd, timeout) == 0 ? 0 : -EAGAIN;
}

bool ble_audio_take_cancel(void)
{
    return atomic_clear(&cancel_read) != 0;
}

size_t ble_audio_response_max(void)
{
    struct bt_conn *conn = ble_app_get_conn();

    if (conn == NULL) {
        return 0;
    }
    uint16_t mtu = bt_gatt_get_mtu(conn);

    return (mtu > ATT_OVERHEAD + 2) ? (size_t)(mtu - ATT_OVERHEAD - 2) : 0;
}

int ble_audio_respond(uint8_t op, int result, const void *payload, size_t len)
{
    uint8_t pkt[2 + 244];
    struct bt_conn *conn = ble_app_get_conn();

    if (conn == NULL || !response_notify_enabled) {
        return -ENOTCONN;
    }
    if (len > sizeof(pkt) - 2 || len > ble_audio_response_max()) {
        return -EMSGSIZE;
    }

    pkt[0] = op;
    pkt[1] = (result == RESULT_MORE) ? RESULT_MORE
                                     : (uint8_t)MIN((result < 0) ? -result : 0, 254);
    if (len) {
        memcpy(&pkt[2], payload, len);
    }

    int err;

    k_mutex_lock(&response_lock, K_FOREVER);
    do {
        err = bt_gatt_notify(conn, &audio_svc.attrs[ATTR_RESPONSE], pkt, len + 2);
        if (err == -ENOMEM) {
            k_msleep(1);            /* TX buffers full, wait for room */
        }
    } while (err == -ENOMEM && ble_app_get_conn() == conn && response_notify_enabled);
    k_mutex_unlock(&response_lock);

    return err;
}

/* ---- Status ---------------------------------------------------------------- */

void ble_audio_set_status(uint8_t flags, int result)
{
    status_flags = flags & (STATUS_RECORDING | STATUS_STREAMING | STATUS_ANALYSING);
    /* Errors as their positive errno number (0 = OK), e.g. 134 = ENOTSUP. */
    status_result = (uint8_t)MIN((result < 0) ? -result : 0, 255);

    notify_status();
    if (status_running()) {
        k_work_reschedule(&status_work, K_MSEC(STATUS_PERIOD_MS));
    } else {
        k_work_cancel_delayable(&status_work);
    }
}

void ble_audio_set_recording_since(int64_t uptime_ms)
{
    recording_since_ms = uptime_ms;
}

void ble_audio_set_transfer(bool active)
{
    transfer_active = active;
    notify_status();
    if (status_running()) {
        k_work_reschedule(&status_work, K_MSEC(STATUS_PERIOD_MS));
    }
}

/* ---- Bowel-sound events ---------------------------------------------------- */

void ble_audio_send_event(const uint8_t *msg)
{
    memcpy(last_event, msg, sizeof(last_event));

    struct bt_conn *conn = ble_app_get_conn();

    if (conn == NULL || !events_notify_enabled ||
        bt_gatt_get_mtu(conn) < BS_MSG_LEN + ATT_OVERHEAD) {
        return;
    }
    int err = bt_gatt_notify(conn, &audio_svc.attrs[ATTR_EVENTS], msg, BS_MSG_LEN);

    if (err) {
        LOG_DBG("Event notify failed: %d", err);
    }
}

/* ---- Live audio sender thread ---------------------------------------------- */

static void sender_thread(void *a, void *b, void *c)
{
    ARG_UNUSED(a);
    ARG_UNUSED(b);
    ARG_UNUSED(c);

    static struct stream_block blk;
    uint8_t pkt[2 + MAX_PAYLOAD];

    rate_window_start = k_uptime_get();

    while (1) {
        k_msgq_get(&pcm_q, &blk, K_FOREVER);

        if (ota_busy()) {
            /* A firmware upload started: drop queued audio so the upload
             * gets the whole link. */
            k_msgq_purge(&pcm_q);
            continue;
        }

        const uint8_t *p = (const uint8_t *)blk.s;
        size_t left = STREAM_BLOCK_BYTES;
        uint16_t frame = blk.first_frame;

        while (left > 0) {
            struct bt_conn *conn = ble_app_get_conn();

            if (conn == NULL || !audio_notify_enabled) {
                /* drop the rest of this block */
                atomic_add(&frames_dropped, (atomic_val_t)(left / FRAME_BYTES));
                break;
            }

            uint16_t mtu = bt_gatt_get_mtu(conn);
            size_t max_payload = (mtu > 5U) ? (size_t)(mtu - ATT_OVERHEAD - 2U) : 0U;

            max_payload = MIN(max_payload, (size_t)MAX_PAYLOAD);
            max_payload -= max_payload % FRAME_BYTES;   /* whole frames only */

            if (max_payload == 0U) {
                k_msleep(10);
                continue;
            }

            size_t n = MIN(left, max_payload);

            sys_put_le16(frame, pkt);
            memcpy(&pkt[2], p, n);

            int err = bt_gatt_notify(conn, &audio_svc.attrs[ATTR_AUDIO], pkt, n + 2);

            if (err == -ENOMEM) {
                k_msleep(1);                /* TX buffers full, retry */
                continue;
            }
            if (err) {
                LOG_WRN("Audio notify failed: %d", err);
                atomic_add(&frames_dropped, (atomic_val_t)(left / FRAME_BYTES));
                break;
            }

            p += n;
            left -= n;
            frame += (uint16_t)(n / FRAME_BYTES);
            atomic_add(&frames_sent, (atomic_val_t)(n / FRAME_BYTES));

            notify_count++;
            int64_t now = k_uptime_get();

            if ((now - rate_window_start) >= 1000) {
                LOG_INF("Notification rate: %u/s (~67/s needed) | dropped %d frames",
                        notify_count, (int)atomic_get(&frames_dropped));
                notify_count = 0;
                rate_window_start = now;
            }
        }
    }
}

K_THREAD_DEFINE(sender_tid, 4096, sender_thread, NULL, NULL, NULL, 7, 0, 0);
