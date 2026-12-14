#include <errno.h>
#include <string.h>

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>

#include "ble_imu.h"
#include "imu.h"

#define BLE_IMU_ATT_NOTIFY_OVERHEAD 3U
#define BLE_IMU_PACKET_MAX (BLE_IMU_PACKET_HEADER_SIZE + (BLE_IMU_MAX_RECORDS * BLE_IMU_RECORD_SIZE))
#define BLE_IMU_QUEUE_DEPTH 12U     /* ~0.75 s of 100 Hz data */
#define BLE_IMU_STATUS_INTERVAL_MS 1000
#define BLE_IMU_SENDER_STACK_SIZE 1024
#define BLE_IMU_SENDER_PRIORITY K_PRIO_PREEMPT(4) /* below the audio sender */

#define BLE_UUID_OPENGUT(id) BT_UUID_128_ENCODE(0x4f470000 | (id), 0x7e2b, 0x4c5e, 0x9b3a, 0x2d6f70656e47)

static const struct bt_uuid_128 imu_service_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0101));
static const struct bt_uuid_128 imu_data_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0102));
static const struct bt_uuid_128 imu_control_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0103));
static const struct bt_uuid_128 imu_status_uuid = BT_UUID_INIT_128(BLE_UUID_OPENGUT(0x0104));

struct imu_packet {
    uint16_t length;
    uint8_t data[BLE_IMU_PACKET_MAX];
};

K_MSGQ_DEFINE(imu_packet_queue, sizeof(struct imu_packet), BLE_IMU_QUEUE_DEPTH, 4);
K_THREAD_STACK_DEFINE(imu_sender_stack, BLE_IMU_SENDER_STACK_SIZE);

static struct k_thread imu_sender_thread;
static volatile bool data_notify_enabled;
static volatile bool status_notify_enabled;
static volatile bool live_on;
static atomic_t restart_packets;        /* set by Bluetooth, consumed by the IMU thread */
static atomic_t records_per_packet = ATOMIC_INIT(BLE_IMU_MAX_RECORDS);

/* Packet being filled by the IMU thread (only that thread touches it). */
static struct imu_packet building;
static uint8_t building_count;
static uint8_t packet_seq;

static void status_work_handler(struct k_work *work);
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

/* ---------- Data path (IMU thread -> queue -> sender thread) ---------- */

static void live_flush(void)
{
    if (building_count == 0U) {
        return;
    }

    building.data[0] = packet_seq++;
    building.data[1] = building_count;
    building.length = BLE_IMU_PACKET_HEADER_SIZE + (building_count * BLE_IMU_RECORD_SIZE);

    if (data_notify_enabled && (k_msgq_put(&imu_packet_queue, &building, K_NO_WAIT) != 0)) {
        Imu_Count_Live(0U, building_count);
    }

    building_count = 0U;
}

static void live_record(uint8_t kind, uint32_t ticks, int16_t x, int16_t y, int16_t z)
{
    uint8_t *record;

    if (atomic_cas(&restart_packets, 1, 0)) {
        building_count = 0U;
        packet_seq = 0U;
    }

    record = &building.data[BLE_IMU_PACKET_HEADER_SIZE + (building_count * BLE_IMU_RECORD_SIZE)];
    record[0] = kind;
    sys_put_le32(ticks, &record[1]);
    sys_put_le16((uint16_t)x, &record[5]);
    sys_put_le16((uint16_t)y, &record[7]);
    sys_put_le16((uint16_t)z, &record[9]);
    building_count++;

    if (building_count >= (uint8_t)atomic_get(&records_per_packet)) {
        live_flush();
    }
}

static void notify_status_soon(void)
{
    (void)k_work_reschedule(&status_work, K_NO_WAIT);
}

static void sender_thread_entry(void *arg1, void *arg2, void *arg3)
{
    static struct imu_packet packet;

    ARG_UNUSED(arg1);
    ARG_UNUSED(arg2);
    ARG_UNUSED(arg3);

    for (;;) {
        uint8_t count;

        (void)k_msgq_get(&imu_packet_queue, &packet, K_FOREVER);
        count = packet.data[1];

        /* NULL connection: every subscribed peer (there is at most one). */
        if (data_notify_enabled &&
            (bt_gatt_notify(NULL, &imu_service.attrs[IMU_DATA_VALUE_ATTR], packet.data, packet.length) == 0)) {
            Imu_Count_Live(count, 0U);
        } else {
            Imu_Count_Live(0U, count);
        }
    }
}

/* ---------- GATT callbacks ---------- */

static bool value_allowed(uint16_t value, const uint16_t *allowed, size_t count)
{
    for (size_t i = 0; i < count; i++) {
        if (allowed[i] == value) {
            return true;
        }
    }

    return false;
}

static void live_start(struct bt_conn *conn, const struct imu_stream_config *cfg)
{
    uint16_t fit = (bt_gatt_get_mtu(conn) - BLE_IMU_ATT_NOTIFY_OVERHEAD - BLE_IMU_PACKET_HEADER_SIZE) /
                   BLE_IMU_RECORD_SIZE;

    k_msgq_purge(&imu_packet_queue);
    atomic_set(&records_per_packet, CLAMP(fit, 1U, BLE_IMU_MAX_RECORDS));
    atomic_set(&restart_packets, 1);
    live_on = true;
    Imu_Use(IMU_USER_LIVE, true, cfg);
}

static void live_stop(void)
{
    live_on = false;
    Imu_Use(IMU_USER_LIVE, false, NULL);
}

static ssize_t op_result(int ret, uint16_t len)
{
    if (ret == -EBUSY) {
        return BT_GATT_ERR(BT_ATT_ERR_PROCEDURE_IN_PROGRESS); /* recording */
    }
    if (ret < 0) {
        return BT_GATT_ERR(BT_ATT_ERR_NOT_SUPPORTED);         /* no IMU */
    }
    return len;
}

static ssize_t control_write(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                             const void *buf, uint16_t len, uint16_t offset, uint8_t flags)
{
    static const uint16_t rates[] = { 25U, 50U, 100U, 200U, 400U };
    static const uint16_t accel_ranges[] = { 2U, 4U, 8U, 16U };
    static const uint16_t gyro_ranges[] = { 125U, 250U, 500U, 1000U, 2000U };
    const uint8_t *data = buf;

    ARG_UNUSED(attr);
    ARG_UNUSED(flags);

    if ((offset != 0U) || (len == 0U)) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }
    if (!Imu_Is_Present()) {
        return BT_GATT_ERR(BT_ATT_ERR_NOT_SUPPORTED);
    }

    switch (data[0]) {
    case BLE_IMU_OP_START: {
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
        if (len == 1U) {
            live_start(conn, NULL); /* config.json settings */
            break;
        }
        cfg.rate_hz = sys_get_le16(&data[1]);
        cfg.accel_range_g = sys_get_le16(&data[3]);
        cfg.gyro_range_dps = sys_get_le16(&data[5]);
        cfg.gravity_rate_hz = MIN(cfg.rate_hz, IMU_DEFAULT_GRAVITY_RATE_HZ);
        if (len == 10U) {
            cfg.gravity_rate_hz = sys_get_le16(&data[7]);
            cfg.flags = data[9];
        }

        if (!value_allowed(cfg.rate_hz, rates, ARRAY_SIZE(rates)) || (cfg.gravity_rate_hz > cfg.rate_hz) ||
            !value_allowed(cfg.accel_range_g, accel_ranges, ARRAY_SIZE(accel_ranges)) ||
            !value_allowed(cfg.gyro_range_dps, gyro_ranges, ARRAY_SIZE(gyro_ranges))) {
            return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
        }

        live_start(conn, &cfg);
        break;
    }
    case BLE_IMU_OP_STOP:
        live_stop();
        break;
    case BLE_IMU_OP_REINIT:
        Imu_Request_Reinit();
        break;
    case BLE_IMU_OP_SELF_TEST:
        return op_result(Imu_Request_Op(IMU_OP_SELF_TEST, NULL), len);
    case BLE_IMU_OP_ACCEL_FOC:
        return op_result(Imu_Request_Op(IMU_OP_ACCEL_FOC, NULL), len);
    case BLE_IMU_OP_GYRO_CAL:
        return op_result(Imu_Request_Op(IMU_OP_GYRO_CAL, NULL), len);
    case BLE_IMU_OP_SAVE:
        return op_result(Imu_Request_Op(IMU_OP_SAVE, NULL), len);
    case BLE_IMU_OP_CLEAR:
        return op_result(Imu_Request_Op(IMU_OP_CLEAR, NULL), len);
    case BLE_IMU_OP_ORIENTATION:
        if (len != 10U) {
            return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
        }
        for (size_t i = 1U; i < 10U; i++) {
            int8_t v = (int8_t)data[i];

            if ((v < -1) || (v > 1)) {
                return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
            }
        }
        return op_result(Imu_Request_Op(IMU_OP_ORIENTATION, (const int8_t *)&data[1]), len);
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
    if (!data_notify_enabled && live_on) {
        live_stop();
    }
}

static void status_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    status_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
    if (status_notify_enabled) {
        notify_status_soon();
    }
}

static void status_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);

    if (status_notify_enabled) {
        imu_status_t status;

        Imu_Get_Status(&status);
        (void)bt_gatt_notify(NULL, &imu_service.attrs[IMU_STATUS_VALUE_ATTR], &status, sizeof(status));
        (void)k_work_reschedule(&status_work, K_MSEC(BLE_IMU_STATUS_INTERVAL_MS));
    }
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(reason);

    data_notify_enabled = false;
    status_notify_enabled = false;
    if (live_on) {
        live_stop();
    }
}

BT_CONN_CB_DEFINE(ble_imu_conn_callbacks) = {
    .disconnected = disconnected,
};

int Ble_Imu_Init(void)
{
    Imu_Set_Live_Sink(live_record, live_flush, notify_status_soon);

    (void)k_thread_create(&imu_sender_thread, imu_sender_stack, K_THREAD_STACK_SIZEOF(imu_sender_stack),
                          sender_thread_entry, NULL, NULL, NULL,
                          BLE_IMU_SENDER_PRIORITY, 0, K_NO_WAIT);
    k_thread_name_set(&imu_sender_thread, "ble_imu");

    return 0;
}
