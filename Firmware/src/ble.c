#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

#include <mdk/nrf52840.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>

#include "PDM.h"
#include "Playback.h"
#include "SD.h"
#include "app_config.h"
#include "ble.h"
#include "ble_file.h"
#include "ble_imu.h"
#include "imu.h"
#include "imu_log.h"
#include "ota.h"
#include "led.h"
#include "phone_stream.h"
#include "remote.h"

#define BLE_PROTOCOL_VERSION 3U /* 3: IMU flags; IMU data and control in the IMU service (ble_imu.h) */
#define BLE_NAME_PREFIX "OpenGUT-"
#define BLE_CONNECTED_LED 4U
#define BLE_AUDIO_HEADER_SIZE 4U
#define BLE_AUDIO_FRAME_SIZE (PDM_STREAM_CHANNELS * sizeof(int16_t))
#define BLE_AUDIO_MAX_FRAMES 60U /* 4 + 240 bytes fills one 251-byte link-layer packet */
#define BLE_AUDIO_MAX_PACKET (BLE_AUDIO_HEADER_SIZE + (BLE_AUDIO_MAX_FRAMES * BLE_AUDIO_FRAME_SIZE))
#define BLE_ATT_NOTIFY_OVERHEAD 3U
#define BLE_AUDIO_QUEUE_DEPTH 16U /* about 240 ms of 4 kHz audio */
#define BLE_STATUS_INTERVAL_MS 1000
#define BLE_SENDER_STACK_SIZE 1536
#define BLE_SENDER_PRIORITY K_PRIO_PREEMPT(3)
#define BLE_CMD_STACK_SIZE 3072 /* SD access with long file names on the stack */
#define BLE_CMD_PRIORITY K_PRIO_PREEMPT(4)
#define BLE_CMD_QUEUE_DEPTH 4U
#define BLE_CMD_MAX_LEN (2U + APP_CONFIG_NAME_MAX_LEN)
#define BLE_RESPONSE_HEADER_SIZE 3U
#define BLE_RESPONSE_MAX_NAME 200U

/* Control opcodes: [opcode][request id][arguments]. A bare 0x01/0x02 byte is also accepted. */
#define BLE_OP_STREAM_START 0x01U
#define BLE_OP_STREAM_STOP 0x02U
#define BLE_OP_SELECT_MODE 0x10U  /* [u8 mode] */
#define BLE_OP_START_MODE 0x11U
#define BLE_OP_STOP_MODE 0x12U
#define BLE_OP_LIST_FILES 0x20U   /* replies: one entry per file, then a final count */
#define BLE_OP_SELECT_FILE 0x21U  /* [file name] */
#define BLE_OP_READ_FILE 0x22U    /* [u32 offset][file name]: download, see ble_file.c */
#define BLE_OP_CANCEL_FILE 0x23U  /* stop a download */
#define BLE_OP_FILE_SIZE 0x24U    /* [file name] -> [u32 size] */
#define BLE_OP_ANALYZE_FILE 0x25U /* [file name]: bowel-sound classifier, see ble_file.c */
#define BLE_OP_PHONE_START 0x30U  /* reply: [u16 credits][u16 frames per packet] */
#define BLE_OP_PHONE_CREDITS 0x31U /* board -> phone: [u16 credits][u16 underruns] */
#define BLE_OP_PHONE_END 0x32U    /* all audio sent: play the rest, then stop */
#define BLE_OP_SET_TIME 0x40U     /* [i64 unix seconds][i16 UTC offset minutes] */
#define BLE_OP_ECHO 0x41U         /* [bytes] -> same bytes + [u64 board uptime, us]: link tests */
#define BLE_RECORD_FOLDER "REC/"

/* Response result byte: 0 done, 1 list entry (more follow), negative errno. */
#define BLE_RESULT_OK 0
#define BLE_RESULT_ENTRY 1

#define BLE_STATUS_STREAMING BIT(0)
#define BLE_STATUS_RECORDING BIT(1)
#define BLE_STATUS_LOOPBACK BIT(2)
#define BLE_STATUS_MODE_RUNNING BIT(3)
#define BLE_STATUS_PHONE_STREAM BIT(4)
#define BLE_STATUS_IMU_PRESENT BIT(5)   /* board has an IMU and config.json leaves it on */
#define BLE_STATUS_IMU_LOGGING BIT(6)   /* the current recording has an _imu.csv */
#define BLE_STATUS_UPDATING BIT(7)      /* a firmware upload is running (modes refused) */

#define BLE_UUID_OPENGUT(id) BT_UUID_128_ENCODE(0x4f470000 | (id), 0x7e2b, 0x4c5e, 0x9b3a, 0x2d6f70656e47)

static const struct bt_uuid_128 opengut_service_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0001));
static const struct bt_uuid_128 audio_char_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0002));
static const struct bt_uuid_128 control_char_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0003));
static const struct bt_uuid_128 status_char_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0004));
static const struct bt_uuid_128 response_char_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0005));
static const struct bt_uuid_128 audio_in_char_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0006));

typedef struct __packed {
    uint8_t version;
    uint8_t flags;
    uint8_t selected_mode;   /* 0 record, 1 loopback, 2 playback */
    uint8_t stream_channels;
    uint16_t stream_rate;
    uint16_t capture_rate;
    uint32_t sent_packets;
    uint32_t dropped_packets;
    /* version 2 */
    uint32_t mode_elapsed_ms;
    int8_t last_result;      /* result of the last mode run: 0 ok, negative errno */
    uint16_t playback_progress; /* 0-1000 */
    uint8_t playback_file_length;
    char playback_file[APP_CONFIG_NAME_MAX_LEN];
} ble_status_t;

#define BLE_STATUS_FIXED_SIZE offsetof(ble_status_t, playback_file)

struct ble_audio_packet {
    uint16_t length;
    uint8_t data[BLE_AUDIO_MAX_PACKET];
};

struct ble_command {
    uint8_t length;
    uint8_t data[BLE_CMD_MAX_LEN];
};

K_MSGQ_DEFINE(ble_audio_queue, sizeof(struct ble_audio_packet), BLE_AUDIO_QUEUE_DEPTH, 4);
K_MSGQ_DEFINE(ble_command_queue, sizeof(struct ble_command), BLE_CMD_QUEUE_DEPTH, 4);
K_MUTEX_DEFINE(ble_conn_lock);
K_THREAD_STACK_DEFINE(ble_sender_stack, BLE_SENDER_STACK_SIZE);
K_THREAD_STACK_DEFINE(ble_cmd_stack, BLE_CMD_STACK_SIZE);

static struct k_thread ble_sender_thread;
static struct k_work_q ble_cmd_workq;
static struct bt_conn *current_conn;
static volatile bool audio_notify_enabled;
static volatile bool status_notify_enabled;
static volatile bool response_notify_enabled;
static atomic_t sent_packets;
static atomic_t dropped_packets;
static char device_name[sizeof(BLE_NAME_PREFIX) + 4];

static void advertising_start_work_handler(struct k_work *work);
static void link_update_work_handler(struct k_work *work);
static void status_work_handler(struct k_work *work);
static void command_work_handler(struct k_work *work);
static K_WORK_DEFINE(advertising_start_work, advertising_start_work_handler);
static K_WORK_DEFINE(link_update_work, link_update_work_handler);
static K_WORK_DEFINE(command_work, command_work_handler);
static K_WORK_DELAYABLE_DEFINE(status_work, status_work_handler);

/*
 * Advertising: fast (100-150 ms) for CONFIG_OPENGUT_ADV_FAST_SECONDS after
 * power-on, a disconnect or a button press, so the app finds the board at once;
 * then slow (1-1.2 s, the Bluetooth GAP slow interval) to save power while no
 * phone is around. CONFIG_OPENGUT_ADV_FAST_SECONDS=0 keeps it fast all the time.
 */
#define BLE_ADV_FAST BT_LE_ADV_CONN_FAST_2
#define BLE_ADV_SLOW BT_LE_ADV_PARAM(BT_LE_ADV_OPT_CONN, BT_GAP_ADV_SLOW_INT_MIN, \
                                     BT_GAP_ADV_SLOW_INT_MAX, NULL)
static void advertising_slow_work_handler(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(advertising_slow_work, advertising_slow_work_handler);
static atomic_t ble_ready;
/* Set by a real disconnect. Stopping connectable advertising also frees a
 * connection object and fires recycled(); only a disconnect may restart
 * advertising from there, or each restart would trigger the next one. */
static atomic_t readvertise_on_recycle;

static ssize_t control_write(struct bt_conn *conn,
                             const struct bt_gatt_attr *attr,
                             const void *buf,
                             uint16_t len,
                             uint16_t offset,
                             uint8_t flags);
static ssize_t status_read(struct bt_conn *conn,
                           const struct bt_gatt_attr *attr,
                           void *buf,
                           uint16_t len,
                           uint16_t offset);
static void audio_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value);
static void status_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value);
static void response_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value);
static ssize_t audio_in_write(struct bt_conn *conn,
                              const struct bt_gatt_attr *attr,
                              const void *buf,
                              uint16_t len,
                              uint16_t offset,
                              uint8_t flags);

BT_GATT_SERVICE_DEFINE(opengut_service,
    BT_GATT_PRIMARY_SERVICE(&opengut_service_uuid),
    BT_GATT_CHARACTERISTIC(&audio_char_uuid.uuid,
                           BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_NONE,
                           NULL, NULL, NULL),
    BT_GATT_CCC(audio_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(&control_char_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
                           BT_GATT_PERM_WRITE,
                           NULL, control_write, NULL),
    BT_GATT_CHARACTERISTIC(&status_char_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ,
                           status_read, NULL, NULL),
    BT_GATT_CCC(status_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(&response_char_uuid.uuid,
                           BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_NONE,
                           NULL, NULL, NULL),
    BT_GATT_CCC(response_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(&audio_in_char_uuid.uuid,
                           BT_GATT_CHRC_WRITE_WITHOUT_RESP | BT_GATT_CHRC_WRITE,
                           BT_GATT_PERM_WRITE,
                           NULL, audio_in_write, NULL),
);

/* Value attribute indices in opengut_service.attrs (declaration + value + CCC per characteristic). */
#define BLE_AUDIO_VALUE_ATTR 2
#define BLE_STATUS_VALUE_ATTR 7
#define BLE_RESPONSE_VALUE_ATTR 10

static const struct bt_data advertising_data[] = {
    BT_DATA_BYTES(BT_DATA_FLAGS, (BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR)),
    BT_DATA(BT_DATA_NAME_COMPLETE, device_name, sizeof(device_name) - 1U),
};

static const struct bt_data scan_response_data[] = {
    BT_DATA_BYTES(BT_DATA_UUID128_ALL, BLE_UUID_OPENGUT(0x0001)),
};

static struct bt_conn *conn_get(void)
{
    struct bt_conn *conn = NULL;

    (void)k_mutex_lock(&ble_conn_lock, K_FOREVER);
    if (current_conn != NULL) {
        conn = bt_conn_ref(current_conn);
    }
    k_mutex_unlock(&ble_conn_lock);

    return conn;
}

static size_t build_status(ble_status_t *status)
{
    uint8_t flags = 0U;
    size_t name_length;

    if (PDM_Is_Streaming()) {
        flags |= BLE_STATUS_STREAMING;
    }

    if (PDM_Is_Recording()) {
        flags |= BLE_STATUS_RECORDING;
    }

    if (PDM_Is_Loopback_Active()) {
        flags |= BLE_STATUS_LOOPBACK;
    }

    if (Remote_Is_Running()) {
        flags |= BLE_STATUS_MODE_RUNNING;
    }

    if (Phone_Stream_Is_Active()) {
        flags |= BLE_STATUS_PHONE_STREAM;
    }

    if (Imu_Is_Present()) {
        flags |= BLE_STATUS_IMU_PRESENT;
    }

    if (Imu_Log_Is_Open()) {
        flags |= BLE_STATUS_IMU_LOGGING;
    }

    if (ota_busy()) {
        flags |= BLE_STATUS_UPDATING;
    }

    status->version = BLE_PROTOCOL_VERSION;
    status->flags = flags;
    status->selected_mode = Remote_Mode();
    status->stream_channels = PDM_STREAM_CHANNELS;
    status->stream_rate = sys_cpu_to_le16(PDM_STREAM_SAMPLE_RATE);
    status->capture_rate = sys_cpu_to_le16((uint16_t)PDM_Capture_Sample_Rate());
    status->sent_packets = sys_cpu_to_le32((uint32_t)atomic_get(&sent_packets));
    status->dropped_packets = sys_cpu_to_le32((uint32_t)atomic_get(&dropped_packets));
    status->mode_elapsed_ms = sys_cpu_to_le32(Remote_Elapsed_Ms());
    status->last_result = Remote_Last_Result();
    status->playback_progress = sys_cpu_to_le16(Playback_Progress_Permille());

    Remote_Get_Playback_File(status->playback_file, sizeof(status->playback_file));
    name_length = strlen(status->playback_file);
    status->playback_file_length = (uint8_t)name_length;

    return BLE_STATUS_FIXED_SIZE + name_length;
}

/* Runs on the capture thread: queue the packet, or drop it if the link is behind. */
static void stream_sink(uint32_t first_frame, const int16_t *frames, uint16_t frame_count)
{
    struct ble_audio_packet packet;
    size_t payload = (size_t)frame_count * BLE_AUDIO_FRAME_SIZE;

    sys_put_le32(first_frame, packet.data);
    memcpy(&packet.data[BLE_AUDIO_HEADER_SIZE], frames, payload);
    packet.length = (uint16_t)(BLE_AUDIO_HEADER_SIZE + payload);

    if (k_msgq_put(&ble_audio_queue, &packet, K_NO_WAIT) != 0) {
        atomic_inc(&dropped_packets);
    }
}

static void ble_sender_thread_entry(void *arg1, void *arg2, void *arg3)
{
    static struct ble_audio_packet packet;

    ARG_UNUSED(arg1);
    ARG_UNUSED(arg2);
    ARG_UNUSED(arg3);

    while (1) {
        struct bt_conn *conn;

        (void)k_msgq_get(&ble_audio_queue, &packet, K_FOREVER);

        conn = conn_get();
        if (conn == NULL) {
            continue;
        }

        /* Blocks while the stack is out of buffers, which backs up the queue. */
        if (audio_notify_enabled &&
            (bt_gatt_notify(conn, &opengut_service.attrs[BLE_AUDIO_VALUE_ATTR],
                            packet.data, packet.length) == 0)) {
            atomic_inc(&sent_packets);
        } else {
            atomic_inc(&dropped_packets);
        }

        bt_conn_unref(conn);
    }
}

static int stream_start(struct bt_conn *conn)
{
    uint16_t mtu_frames;

    if (!audio_notify_enabled) {
        return -EACCES;
    }

    mtu_frames = (bt_gatt_get_mtu(conn) - BLE_ATT_NOTIFY_OVERHEAD - BLE_AUDIO_HEADER_SIZE) /
                 BLE_AUDIO_FRAME_SIZE;

    k_msgq_purge(&ble_audio_queue);
    atomic_set(&sent_packets, 0);
    atomic_set(&dropped_packets, 0);

    return PDM_Stream_Start(stream_sink, MIN(mtu_frames, BLE_AUDIO_MAX_FRAMES));
}

int Ble_Response_Notify(struct bt_conn *conn, const uint8_t *message, size_t length,
                        bt_gatt_complete_func_t done, void *user_data)
{
    struct bt_gatt_notify_params params = {
        .attr = &opengut_service.attrs[BLE_RESPONSE_VALUE_ATTR],
        .data = message,
        .len = (uint16_t)length,
        .func = done,
        .user_data = user_data,
    };

    if (!response_notify_enabled) {
        return -EACCES;
    }
    if (length > Ble_Response_Max(conn)) {
        return -EMSGSIZE;
    }
    return bt_gatt_notify_cb(conn, &params);
}

size_t Ble_Response_Max(struct bt_conn *conn)
{
    uint16_t mtu = bt_gatt_get_mtu(conn);

    return (mtu > BLE_ATT_NOTIFY_OVERHEAD) ? (size_t)(mtu - BLE_ATT_NOTIFY_OVERHEAD) : 0U;
}

/* Sends [opcode][request id][result][payload] on the Response characteristic. */
static void respond(struct bt_conn *conn,
                    uint8_t opcode,
                    uint8_t request_id,
                    int result,
                    const void *payload,
                    size_t payload_length)
{
    uint8_t message[BLE_RESPONSE_HEADER_SIZE + 6U + BLE_RESPONSE_MAX_NAME];

    if (!response_notify_enabled) {
        return;
    }

    payload_length = MIN(payload_length, sizeof(message) - BLE_RESPONSE_HEADER_SIZE);
    message[0] = opcode;
    message[1] = request_id;
    message[2] = (uint8_t)(int8_t)CLAMP(result, INT8_MIN, INT8_MAX);
    if (payload_length > 0U) {
        memcpy(&message[BLE_RESPONSE_HEADER_SIZE], payload, payload_length);
    }

    (void)bt_gatt_notify(conn, &opengut_service.attrs[BLE_RESPONSE_VALUE_ATTR],
                         message, BLE_RESPONSE_HEADER_SIZE + payload_length);
}

struct list_context {
    struct bt_conn *conn;
    uint8_t request_id;
    uint16_t index;
    const char *prefix; /* folder prepended to each name, e.g. "REC/" */
};

/* One response per file: [u16 index][u32 size][name]. */
static void list_file(const char *name, size_t size, void *context)
{
    struct list_context *list = context;
    uint8_t entry[6U + BLE_RESPONSE_MAX_NAME];
    size_t prefix_length = strlen(list->prefix);
    size_t name_length = MIN(strlen(name), BLE_RESPONSE_MAX_NAME - prefix_length);

    sys_put_le16(list->index, &entry[0]);
    sys_put_le32((uint32_t)size, &entry[2]);
    memcpy(&entry[6], list->prefix, prefix_length);
    memcpy(&entry[6U + prefix_length], name, name_length);

    respond(list->conn, BLE_OP_LIST_FILES, list->request_id, BLE_RESULT_ENTRY,
            entry, 6U + prefix_length + name_length);
    list->index++;
}

static int select_file(const uint8_t *name, size_t length)
{
    char file_name[APP_CONFIG_NAME_MAX_LEN];
    char path[sizeof("/SD:/") + APP_CONFIG_NAME_MAX_LEN];
    size_t size;
    int ret;

    if ((length == 0U) || (length >= sizeof(file_name)) || (memchr(name, '\0', length) != NULL)) {
        return -EINVAL;
    }

    memcpy(file_name, name, length);
    file_name[length] = '\0';

    /* Files in the card root (stimuli) or in REC/ (recordings), nothing else. */
    {
        const char *slash = strchr(file_name, '/');

        if ((slash != NULL) &&
            ((strncasecmp(file_name, BLE_RECORD_FOLDER, strlen(BLE_RECORD_FOLDER)) != 0) ||
             (strchr(slash + 1, '/') != NULL))) {
            return -EINVAL;
        }
    }

    if ((length < 4U) || (strcasecmp(&file_name[length - 4U], ".wav") != 0)) {
        return -ENOTSUP;
    }

    (void)snprintf(path, sizeof(path), "/SD:/%s", file_name);
    ret = SD_File_Size(path, &size);
    if (ret < 0) {
        return ret;
    }

    Remote_Set_Playback_File(file_name);
    return 0;
}

static void handle_command(struct bt_conn *conn, const struct ble_command *command)
{
    const uint8_t *args = &command->data[2];
    size_t args_length = command->length - 2U;
    uint8_t opcode = command->data[0];
    uint8_t request_id = command->data[1];
    int ret;

    switch (opcode) {
    case BLE_OP_STREAM_START:
        ret = stream_start(conn);
        break;
    case BLE_OP_STREAM_STOP:
        ret = PDM_Stream_Stop();
        break;
    case BLE_OP_SELECT_MODE:
        if (args_length != 1U || args[0] >= APP_MODE_COUNT) {
            ret = -EINVAL;
        } else if (Remote_Is_Running()) {
            ret = -EBUSY;
        } else {
            ret = Remote_Post(REMOTE_SELECT_MODE, args[0]);
        }
        break;
    case BLE_OP_START_MODE:
        ret = Remote_Is_Running() ? -EBUSY : Remote_Post(REMOTE_START_MODE, 0U);
        break;
    case BLE_OP_STOP_MODE:
        ret = Remote_Post(REMOTE_STOP_MODE, 0U);
        break;
    case BLE_OP_LIST_FILES: {
        struct list_context list = {
            .conn = conn,
            .request_id = request_id,
            .prefix = "",
        };
        uint8_t count[2];

        /* Stimuli in the card root, then recordings in REC/. */
        ret = SD_List_Files("/SD:", ".wav", list_file, &list);
        if (ret >= 0) {
            list.prefix = BLE_RECORD_FOLDER;
            ret = SD_List_Files(PDM_RECORD_DIR, ".wav", list_file, &list);
        }

        if (ret >= 0) {
            sys_put_le16(list.index, count);
            respond(conn, opcode, request_id, BLE_RESULT_OK, count, sizeof(count));
            return;
        }
        break;
    }
    case BLE_OP_SELECT_FILE:
        ret = Remote_Is_Running() ? -EBUSY : select_file(args, args_length);
        break;
    case BLE_OP_READ_FILE:
        if (args_length < 5U) {
            ret = -EINVAL;
            break;
        }
        ret = Ble_File_Read(conn, request_id, sys_get_le32(args), &args[4], args_length - 4U);
        if (ret == 0) {
            return; /* the file thread sends the data and the final reply */
        }
        break;
    case BLE_OP_ANALYZE_FILE:
        ret = Ble_File_Analyze(conn, request_id, args, args_length);
        if (ret == 0) {
            return; /* the file thread sends progress, events and the result */
        }
        break;
    case BLE_OP_CANCEL_FILE:
        Ble_File_Cancel();
        ret = 0;
        break;
    case BLE_OP_FILE_SIZE: {
        uint32_t size = 0U;
        uint8_t reply[4];

        ret = Remote_Is_Running() ? -EBUSY : Ble_File_Size(args, args_length, &size);
        if (ret == 0) {
            sys_put_le32(size, reply);
            respond(conn, opcode, request_id, BLE_RESULT_OK, reply, sizeof(reply));
            return;
        }
        break;
    }
    case BLE_OP_PHONE_START: {
        uint8_t reply[4];

        if (Remote_Is_Running()) {
            ret = -EBUSY;
            break;
        }

        /*
         * Every packet must carry exactly PHONE_STREAM_MAX_FRAMES frames (one I2S
         * block), so refuse a link too small for one packet per write rather
         * than play gaps.
         */
        if (bt_gatt_get_mtu(conn) < PHONE_STREAM_MIN_MTU) {
            ret = -EMSGSIZE;
            break;
        }

        /* Open the queue first so packets sent right after the reply are kept. */
        Phone_Stream_Prepare();
        ret = Remote_Post(REMOTE_START_PHONE_STREAM, 0U);
        if (ret < 0) {
            break;
        }

        sys_put_le16(PHONE_STREAM_QUEUE_DEPTH, &reply[0]);
        sys_put_le16(PHONE_STREAM_MAX_FRAMES, &reply[2]);
        respond(conn, opcode, request_id, BLE_RESULT_OK, reply, sizeof(reply));
        Ble_Notify_Status();
        return;
    }
    case BLE_OP_PHONE_END:
        Phone_Stream_End();
        ret = 0;
        break;
    case BLE_OP_SET_TIME:
        if (args_length != 10U) {
            ret = -EINVAL;
        } else {
            Remote_Set_Clock((int64_t)sys_get_le64(&args[0]), (int16_t)sys_get_le16(&args[8]));
            ret = 0;
        }
        break;
    case BLE_OP_ECHO: {
        /* Answered at once and without a status update, so the round trip
         * measures the link (Software/ble_test). */
        uint8_t reply[BLE_CMD_MAX_LEN + sizeof(uint64_t)];

        memcpy(reply, args, args_length);
        sys_put_le64(k_ticks_to_us_floor64(k_uptime_ticks()), &reply[args_length]);
        respond(conn, opcode, request_id, BLE_RESULT_OK, reply, args_length + sizeof(uint64_t));
        return;
    }
    default:
        ret = -ENOTSUP;
        break;
    }

    respond(conn, opcode, request_id, (ret < 0) ? ret : BLE_RESULT_OK, NULL, 0U);
    Ble_Notify_Status();
}

/* Runs on its own thread: commands may touch the SD card and block. */
static void command_work_handler(struct k_work *work)
{
    struct ble_command command;

    ARG_UNUSED(work);

    while (k_msgq_get(&ble_command_queue, &command, K_NO_WAIT) == 0) {
        struct bt_conn *conn = conn_get();

        if (conn == NULL) {
            continue;
        }

        handle_command(conn, &command);
        bt_conn_unref(conn);
    }
}

static ssize_t control_write(struct bt_conn *conn,
                             const struct bt_gatt_attr *attr,
                             const void *buf,
                             uint16_t len,
                             uint16_t offset,
                             uint8_t flags)
{
    struct ble_command command;

    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);

    if ((offset != 0U) || (len == 0U) || (len > sizeof(command.data))) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    if (len == 1U) {
        /* Legacy form: a bare stream start/stop byte, request id 0. */
        command.data[0] = ((const uint8_t *)buf)[0];
        command.data[1] = 0U;
        command.length = 2U;
    } else {
        memcpy(command.data, buf, len);
        command.length = (uint8_t)len;
    }

    /* Never block the Bluetooth thread: the work queue does the rest. */
    if (k_msgq_put(&ble_command_queue, &command, K_NO_WAIT) != 0) {
        return BT_GATT_ERR(BT_ATT_ERR_PREPARE_QUEUE_FULL);
    }

    (void)k_work_submit_to_queue(&ble_cmd_workq, &command_work);
    return len;
}

/* Phone audio: hand straight to the stream queue (never blocks). */
static ssize_t audio_in_write(struct bt_conn *conn,
                              const struct bt_gatt_attr *attr,
                              const void *buf,
                              uint16_t len,
                              uint16_t offset,
                              uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);

    if (offset != 0U) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }

    Phone_Stream_Push(buf, len);
    return len;
}

static ssize_t status_read(struct bt_conn *conn,
                           const struct bt_gatt_attr *attr,
                           void *buf,
                           uint16_t len,
                           uint16_t offset)
{
    ble_status_t status;
    size_t size = build_status(&status);

    return bt_gatt_attr_read(conn, attr, buf, len, offset, &status, size);
}

static void audio_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    audio_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
    if (!audio_notify_enabled) {
        (void)PDM_Stream_Stop();
    }
}

static void status_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    status_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
    if (status_notify_enabled) {
        k_work_reschedule(&status_work, K_NO_WAIT);
    }
}

static void response_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    response_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

static void status_work_handler(struct k_work *work)
{
    struct bt_conn *conn = conn_get();

    ARG_UNUSED(work);

    if (conn == NULL) {
        return;
    }

    if (status_notify_enabled) {
        ble_status_t status;
        size_t size = build_status(&status);

        (void)bt_gatt_notify(conn, &opengut_service.attrs[BLE_STATUS_VALUE_ATTR], &status, size);
    }

    bt_conn_unref(conn);
    k_work_reschedule(&status_work, K_MSEC(BLE_STATUS_INTERVAL_MS));
}

static void mtu_exchanged(struct bt_conn *conn, uint8_t err, struct bt_gatt_exchange_params *params)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(err);
    ARG_UNUSED(params);
}

static void link_update_work_handler(struct k_work *work)
{
    static struct bt_gatt_exchange_params mtu_params = {
        .func = mtu_exchanged,
    };
    struct bt_conn *conn = conn_get();

    ARG_UNUSED(work);

    if (conn == NULL) {
        return;
    }

    /*
     * Ask for the fast 2M PHY, full-size link packets and a 247-byte MTU, so a
     * live stream packet carries 60 frames. The phone may decline: iOS grants 185
     * (44 frames); the live stream sizes its packets from the MTU actually granted.
     */
    (void)bt_conn_le_phy_update(conn, BT_CONN_LE_PHY_PARAM_2M);
    (void)bt_conn_le_data_len_update(conn, BT_LE_DATA_LEN_PARAM_MAX);
    (void)bt_gatt_exchange_mtu(conn, &mtu_params);
    bt_conn_unref(conn);
}

static bool phone_connected(void)
{
    struct bt_conn *conn = conn_get();

    if (conn == NULL) {
        return false;
    }

    bt_conn_unref(conn);
    return true;
}

/* (Re)starts advertising with new parameters: the interval of a running
 * advertising set cannot be changed, so it is stopped first. */
static int advertising_restart(const struct bt_le_adv_param *param)
{
    (void)bt_le_adv_stop();
    return bt_le_adv_start(param,
                           advertising_data, ARRAY_SIZE(advertising_data),
                           scan_response_data, ARRAY_SIZE(scan_response_data));
}

static int advertising_start_fast(void)
{
    int ret = advertising_restart(BLE_ADV_FAST);

    if ((ret == 0) && (CONFIG_OPENGUT_ADV_FAST_SECONDS > 0)) {
        (void)k_work_reschedule(&advertising_slow_work,
                                K_SECONDS(CONFIG_OPENGUT_ADV_FAST_SECONDS));
    }

    return ret;
}

static void advertising_start_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);

    if (!phone_connected()) {
        (void)advertising_start_fast();
    }
}

static void advertising_slow_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);

    /* A phone connected in the meantime: advertising has already stopped. */
    if (!phone_connected()) {
        (void)advertising_restart(BLE_ADV_SLOW);
    }
}

void Ble_Adv_Wake(void)
{
    /* Safe from an interrupt: the restart runs on the system work queue. */
    if (atomic_get(&ble_ready) != 0) {
        (void)k_work_submit(&advertising_start_work);
    }
}

static void connected(struct bt_conn *conn, uint8_t err)
{
    if (err != 0U) {
        return;
    }

    (void)k_mutex_lock(&ble_conn_lock, K_FOREVER);
    current_conn = bt_conn_ref(conn);
    k_mutex_unlock(&ble_conn_lock);

    /* Connected: advertising has stopped, no switch to slow needed. */
    (void)k_work_cancel_delayable(&advertising_slow_work);

    /*
     * The PHY and data length requests wait for the controller's reply, which
     * is delivered on this same Bluetooth thread: calling them here deadlocks.
     */
    (void)k_work_submit(&link_update_work);

    (void)Led(BLE_CONNECTED_LED, start);
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(reason);

    (void)PDM_Stream_Stop();
    Ble_File_Cancel();
    audio_notify_enabled = false;
    status_notify_enabled = false;
    response_notify_enabled = false;

    (void)k_mutex_lock(&ble_conn_lock, K_FOREVER);
    if (current_conn == conn) {
        bt_conn_unref(current_conn);
        current_conn = NULL;
    }
    k_mutex_unlock(&ble_conn_lock);

    (void)Led(BLE_CONNECTED_LED, stop);

    atomic_set(&readvertise_on_recycle, 1);
}

static void recycled(void)
{
    /* The phone's connection object is free again: advertise for the next
     * phone. Ignore the recycles caused by our own advertising restarts. */
    if (atomic_cas(&readvertise_on_recycle, 1, 0)) {
        (void)k_work_submit(&advertising_start_work);
    }
}

BT_CONN_CB_DEFINE(ble_conn_callbacks) = {
    .connected = connected,
    .disconnected = disconnected,
    .recycled = recycled,
};

int Ble_Init(void)
{
    int ret;

    /* Unique name per board, from the chip's factory device ID. */
    (void)snprintf(device_name, sizeof(device_name), BLE_NAME_PREFIX "%04X",
                   (unsigned int)(NRF_FICR->DEVICEID[0] & 0xFFFFU));

    ret = bt_enable(NULL);
    if (ret < 0) {
        return ret;
    }

    ret = bt_set_name(device_name);
    if (ret < 0) {
        return ret;
    }

    (void)Ble_Imu_Init();

    k_work_queue_start(&ble_cmd_workq,
                       ble_cmd_stack,
                       K_THREAD_STACK_SIZEOF(ble_cmd_stack),
                       BLE_CMD_PRIORITY,
                       NULL);

    (void)k_thread_create(&ble_sender_thread,
                          ble_sender_stack,
                          K_THREAD_STACK_SIZEOF(ble_sender_stack),
                          ble_sender_thread_entry,
                          NULL,
                          NULL,
                          NULL,
                          BLE_SENDER_PRIORITY,
                          0,
                          K_NO_WAIT);

    ret = advertising_start_fast();
    if (ret == 0) {
        atomic_set(&ble_ready, 1);
    }

    return ret;
}

bool Ble_Is_Connected(void)
{
    return current_conn != NULL;
}

void Ble_Notify_Status(void)
{
    (void)k_work_reschedule(&status_work, K_NO_WAIT);
}

void Ble_Send_Phone_Credits(uint16_t credits, uint16_t underruns)
{
    struct bt_conn *conn = conn_get();
    uint8_t payload[4];

    if (conn == NULL) {
        return;
    }

    sys_put_le16(credits, &payload[0]);
    sys_put_le16(underruns, &payload[2]);
    respond(conn, BLE_OP_PHONE_CREDITS, 0U, BLE_RESULT_OK, payload, sizeof(payload));
    bt_conn_unref(conn);
}
