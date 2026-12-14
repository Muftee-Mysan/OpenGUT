#include <errno.h>
#include <stdio.h>
#include <string.h>

#include <mdk/nrf52840.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/byteorder.h>

#include "board.h"
#include "imu.h"
#include "imu_ble.h"

#define BLE_NAME_PREFIX "OpenGUT-IMU-"
#define BLE_ATT_NOTIFY_OVERHEAD 3U
#define BLE_PACKET_MAX (IMU_BLE_PACKET_HEADER_SIZE + (IMU_BLE_MAX_RECORDS * IMU_BLE_RECORD_SIZE))
#define BLE_QUEUE_DEPTH 16U
#define BLE_STATUS_INTERVAL_MS 1000
#define BLE_SENDER_STACK_SIZE 1536
#define BLE_SENDER_PRIORITY K_PRIO_PREEMPT(3)

#define BLE_UUID_OPENGUT(id) BT_UUID_128_ENCODE(0x4f470000 | (id), 0x7e2b, 0x4c5e, 0x9b3a, 0x2d6f70656e47)

static const struct bt_uuid_128 imu_service_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0101));
static const struct bt_uuid_128 imu_data_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0102));
static const struct bt_uuid_128 imu_control_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0103));
static const struct bt_uuid_128 imu_status_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0104));

struct imu_packet {
    uint16_t length;
    uint8_t data[BLE_PACKET_MAX];
};

K_MSGQ_DEFINE(imu_packet_queue, sizeof(struct imu_packet), BLE_QUEUE_DEPTH, 4);
K_MUTEX_DEFINE(conn_lock);
K_THREAD_STACK_DEFINE(sender_stack, BLE_SENDER_STACK_SIZE);

static struct k_thread sender_thread;
static struct bt_conn *current_conn;
static volatile bool data_notify_enabled;
static volatile bool status_notify_enabled;
static char device_name[sizeof(BLE_NAME_PREFIX) + 4];

/* Packet being filled by the IMU thread (only that thread touches it). */
static struct imu_packet building;
static uint8_t building_count;
static uint8_t packet_seq;
static uint8_t records_per_packet = IMU_BLE_MAX_RECORDS;

static void advertising_start_work_handler(struct k_work *work);
static void link_update_work_handler(struct k_work *work);
static void status_work_handler(struct k_work *work);
static K_WORK_DEFINE(advertising_start_work, advertising_start_work_handler);
static K_WORK_DEFINE(link_update_work, link_update_work_handler);
static K_WORK_DELAYABLE_DEFINE(status_work, status_work_handler);

static ssize_t control_write(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                             const void *buf, uint16_t len, uint16_t offset, uint8_t flags);
static ssize_t status_read(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                           void *buf, uint16_t len, uint16_t offset);
static void data_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value);
static void status_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value);

BT_GATT_SERVICE_DEFINE(imu_service,
    BT_GATT_PRIMARY_SERVICE(&imu_service_uuid),
    BT_GATT_CHARACTERISTIC(&imu_data_uuid.uuid, BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(data_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(&imu_control_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
                           BT_GATT_PERM_WRITE, NULL, control_write, NULL),
    BT_GATT_CHARACTERISTIC(&imu_status_uuid.uuid, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ, status_read, NULL, NULL),
    BT_GATT_CCC(status_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
);

#define IMU_DATA_VALUE_ATTR 2
#define IMU_STATUS_VALUE_ATTR 7

static const struct bt_data advertising_data[] = {
    BT_DATA_BYTES(BT_DATA_FLAGS, (BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR)),
    BT_DATA(BT_DATA_NAME_COMPLETE, device_name, sizeof(device_name) - 1U),
};

static const struct bt_data scan_response_data[] = {
    BT_DATA_BYTES(BT_DATA_UUID128_ALL, BLE_UUID_OPENGUT(0x0101)),
};

static struct bt_conn *conn_get(void)
{
    struct bt_conn *conn = NULL;

    (void)k_mutex_lock(&conn_lock, K_FOREVER);
    if (current_conn != NULL) {
        conn = bt_conn_ref(current_conn);
    }
    k_mutex_unlock(&conn_lock);

    return conn;
}

/* ---------- Data path (IMU thread -> queue -> sender thread) ---------- */

void Imu_Ble_Stream_Reset(void)
{
    struct bt_conn *conn = conn_get();

    building_count = 0U;
    packet_seq = 0U;
    records_per_packet = IMU_BLE_MAX_RECORDS;

    if (conn != NULL) {
        uint16_t fit = (bt_gatt_get_mtu(conn) - BLE_ATT_NOTIFY_OVERHEAD - IMU_BLE_PACKET_HEADER_SIZE) /
                       IMU_BLE_RECORD_SIZE;

        records_per_packet = (uint8_t)CLAMP(fit, 1U, IMU_BLE_MAX_RECORDS);
        bt_conn_unref(conn);
    }
}

void Imu_Ble_Flush(void)
{
    if (building_count == 0U) {
        return;
    }

    building.data[0] = packet_seq++;
    building.data[1] = building_count;
    building.length = IMU_BLE_PACKET_HEADER_SIZE + (building_count * IMU_BLE_RECORD_SIZE);

    if (!data_notify_enabled) {
        /* Nobody listening: discard without counting. */
    } else if (k_msgq_put(&imu_packet_queue, &building, K_NO_WAIT) != 0) {
        Imu_Count_Records(0U, building_count);
    }

    building_count = 0U;
}

void Imu_Ble_Push_Record(uint8_t kind, uint32_t timestamp, int16_t x, int16_t y, int16_t z)
{
    uint8_t *record = &building.data[IMU_BLE_PACKET_HEADER_SIZE + (building_count * IMU_BLE_RECORD_SIZE)];

    record[0] = kind;
    sys_put_le32(timestamp, &record[1]);
    sys_put_le16((uint16_t)x, &record[5]);
    sys_put_le16((uint16_t)y, &record[7]);
    sys_put_le16((uint16_t)z, &record[9]);
    building_count++;

    if (building_count >= records_per_packet) {
        Imu_Ble_Flush();
    }
}

static void sender_thread_entry(void *arg1, void *arg2, void *arg3)
{
    struct imu_packet packet;

    ARG_UNUSED(arg1);
    ARG_UNUSED(arg2);
    ARG_UNUSED(arg3);

    for (;;) {
        (void)k_msgq_get(&imu_packet_queue, &packet, K_FOREVER);

        uint8_t count = packet.data[1];
        struct bt_conn *conn = conn_get();

        if ((conn != NULL) && data_notify_enabled &&
            (bt_gatt_notify(conn, &imu_service.attrs[IMU_DATA_VALUE_ATTR], packet.data, packet.length) == 0)) {
            Imu_Count_Records(count, 0U);
        } else {
            Imu_Count_Records(0U, count);
        }

        if (conn != NULL) {
            bt_conn_unref(conn);
        }
    }
}

/* ---------- GATT callbacks ---------- */

static bool range_allowed(uint16_t value, const uint16_t *allowed, size_t count)
{
    for (size_t i = 0; i < count; i++) {
        if (allowed[i] == value) {
            return true;
        }
    }

    return false;
}

static ssize_t control_write(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                             const void *buf, uint16_t len, uint16_t offset, uint8_t flags)
{
    static const uint16_t accel_ranges[] = { 2U, 4U, 8U, 16U };
    static const uint16_t gyro_ranges[] = { 125U, 250U, 500U, 1000U, 2000U };
    const uint8_t *data = buf;

    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);

    if ((offset != 0U) || (len == 0U)) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    switch (data[0]) {
    case IMU_BLE_OP_START: {
        struct imu_stream_config cfg = {
            .rate_hz = IMU_DEFAULT_RATE_HZ,
            .accel_range_g = IMU_DEFAULT_ACCEL_RANGE_G,
            .gyro_range_dps = IMU_DEFAULT_GYRO_RANGE_DPS,
            .gravity_rate_hz = IMU_DEFAULT_GRAVITY_RATE_HZ,
            .flags = IMU_DEFAULT_STREAM_FLAGS,
        };

        if ((len != 1U) && (len != 7U) && (len != 10U)) {
            return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
        }
        if (len >= 7U) {
            cfg.rate_hz = sys_get_le16(&data[1]);
            cfg.accel_range_g = sys_get_le16(&data[3]);
            cfg.gyro_range_dps = sys_get_le16(&data[5]);
            cfg.gravity_rate_hz = MIN(cfg.rate_hz, IMU_DEFAULT_GRAVITY_RATE_HZ);
        }
        if (len == 10U) {
            cfg.gravity_rate_hz = sys_get_le16(&data[7]);
            cfg.flags = data[9];
        }

        if ((cfg.rate_hz == 0U) || (cfg.rate_hz > 400U) || (cfg.gravity_rate_hz > 400U) ||
            !range_allowed(cfg.accel_range_g, accel_ranges, ARRAY_SIZE(accel_ranges)) ||
            !range_allowed(cfg.gyro_range_dps, gyro_ranges, ARRAY_SIZE(gyro_ranges))) {
            return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
        }

        Imu_Request_Start(&cfg);
        break;
    }
    case IMU_BLE_OP_STOP:
        Imu_Request_Stop();
        break;
    case IMU_BLE_OP_REINIT:
        Imu_Request_Reinit();
        break;
    case IMU_BLE_OP_SELF_TEST:
        Imu_Request_Op(IMU_OP_SELF_TEST, NULL);
        break;
    case IMU_BLE_OP_ACCEL_FOC:
        Imu_Request_Op(IMU_OP_ACCEL_FOC, NULL);
        break;
    case IMU_BLE_OP_GYRO_CAL:
        Imu_Request_Op(IMU_OP_GYRO_CAL, NULL);
        break;
    case IMU_BLE_OP_SAVE:
        Imu_Request_Op(IMU_OP_SAVE, NULL);
        break;
    case IMU_BLE_OP_CLEAR:
        Imu_Request_Op(IMU_OP_CLEAR, NULL);
        break;
    case IMU_BLE_OP_ORIENTATION:
        if (len != 10U) {
            return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
        }
        for (size_t i = 1U; i < 10U; i++) {
            int8_t v = (int8_t)data[i];

            if ((v < -1) || (v > 1)) {
                return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
            }
        }
        Imu_Request_Op(IMU_OP_ORIENTATION, (const int8_t *)&data[1]);
        break;
    default:
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    }

    return len;
}

static ssize_t status_read(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                           void *buf, uint16_t len, uint16_t offset)
{
    imu_status_t status;

    Imu_Get_Status(&status);

    return bt_gatt_attr_read(conn, attr, buf, len, offset, &status, sizeof(status));
}

static void data_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    data_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

static void status_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    status_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
    if (status_notify_enabled) {
        Imu_Ble_Notify_Status();
    }
}

static void status_work_handler(struct k_work *work)
{
    struct bt_conn *conn = conn_get();

    ARG_UNUSED(work);

    if (conn != NULL) {
        if (status_notify_enabled) {
            imu_status_t status;

            Imu_Get_Status(&status);
            (void)bt_gatt_notify(conn, &imu_service.attrs[IMU_STATUS_VALUE_ATTR], &status, sizeof(status));
        }
        bt_conn_unref(conn);
    }

    k_work_reschedule(&status_work, K_MSEC(BLE_STATUS_INTERVAL_MS));
}

void Imu_Ble_Notify_Status(void)
{
    (void)k_work_reschedule(&status_work, K_NO_WAIT);
}

/* ---------- Connection handling ---------- */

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

    (void)bt_conn_le_phy_update(conn, BT_CONN_LE_PHY_PARAM_2M);
    (void)bt_conn_le_data_len_update(conn, BT_LE_DATA_LEN_PARAM_MAX);
    (void)bt_gatt_exchange_mtu(conn, &mtu_params);
    bt_conn_unref(conn);
}

static void advertising_start_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);

    (void)bt_le_adv_start(BT_LE_ADV_CONN_FAST_2,
                          advertising_data, ARRAY_SIZE(advertising_data),
                          scan_response_data, ARRAY_SIZE(scan_response_data));
}

static void connected(struct bt_conn *conn, uint8_t err)
{
    if (err != 0U) {
        return;
    }

    (void)k_mutex_lock(&conn_lock, K_FOREVER);
    current_conn = bt_conn_ref(conn);
    k_mutex_unlock(&conn_lock);

    /* PHY/data-length requests block on this BT thread: run them from a work item. */
    (void)k_work_submit(&link_update_work);
    Board_Led(LED_BLE, true);
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(reason);

    data_notify_enabled = false;
    status_notify_enabled = false;
    Imu_Request_Stop();

    (void)k_mutex_lock(&conn_lock, K_FOREVER);
    if (current_conn == conn) {
        bt_conn_unref(current_conn);
        current_conn = NULL;
    }
    k_mutex_unlock(&conn_lock);

    Board_Led(LED_BLE, false);
}

static void recycled(void)
{
    (void)k_work_submit(&advertising_start_work);
}

BT_CONN_CB_DEFINE(imu_conn_callbacks) = {
    .connected = connected,
    .disconnected = disconnected,
    .recycled = recycled,
};

int Imu_Ble_Init(void)
{
    int ret;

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

    (void)k_thread_create(&sender_thread, sender_stack, K_THREAD_STACK_SIZEOF(sender_stack),
                          sender_thread_entry, NULL, NULL, NULL,
                          BLE_SENDER_PRIORITY, 0, K_NO_WAIT);

    k_work_reschedule(&status_work, K_MSEC(BLE_STATUS_INTERVAL_MS));

    return bt_le_adv_start(BT_LE_ADV_CONN_FAST_2,
                           advertising_data, ARRAY_SIZE(advertising_data),
                           scan_response_data, ARRAY_SIZE(scan_response_data));
}
