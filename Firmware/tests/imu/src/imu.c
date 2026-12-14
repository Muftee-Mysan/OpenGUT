/*
 * BHI360 bring-up, streaming and calibration for the OpenGUT v3 PCB.
 *
 * The BHI360 has no flash on this board, so every power-up uploads Bosch's
 * bsxsam firmware image (~88 KB) to its RAM over I2C, boots it, then applies
 * the calibration stored in the nRF flash (axis remap + offsets).
 *
 * Streams: corrected accelerometer (4), corrected gyroscope (13), gravity (28),
 * linear acceleration (31), any-motion (143) and no-motion (159) events, and
 * calibration accuracy (meta events). HIRQ (P1.06) signals FIFO data.
 *
 * All I2C traffic happens on the IMU thread; other threads only post commands.
 */

#include <errno.h>
#include <string.h>

#include <zephyr/device.h>
#include <zephyr/devicetree.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/kernel.h>
#include <zephyr/spinlock.h>

#include "bhi360.h"
#include "bhi360_event_data.h"
#include "bhi360_hif.h"
#include "bhi360_phy_sensor_ctrl_param.h"
#include "bhi360_system_param.h"
#include "bhi360_virtual_sensor_conf_param.h"
#include "Bosch_Shuttle3_BHI360_bsxsam.fw.h"

#include "board.h"
#include "imu.h"
#include "imu_ble.h"
#include "imu_store.h"

#define IMU_I2C_ADDR 0x28U
#define IMU_RW_LEN 256U              /* largest single I2C read/write the API issues */
#define IMU_WORK_BUFFER_SIZE 2048U   /* FIFO parse buffer */
#define IMU_THREAD_STACK_SIZE 3072
#define IMU_THREAD_PRIORITY K_PRIO_PREEMPT(5)
#define IMU_POLL_MS 50               /* FIFO read even without HIRQ (missed edge guard) */
#define IMU_LATENCY_MS 20U           /* let the BHI360 batch ~20 ms of samples per interrupt */
#define IMU_EVENT_RATE_HZ 1.0f       /* any/no-motion sensors report at 1 Hz */
#define IMU_RESET_LOW_MS 5
#define IMU_RESET_BOOT_MS 50
#define IMU_XYZ_EVENT_SIZE 7U        /* sensor ID + 3 x int16 */
#define IMU_FOC_SUCCESS 0U
#define IMU_CRT_SUCCESS 0U

enum imu_command_type {
    IMU_CMD_START,
    IMU_CMD_STOP,
    IMU_CMD_REINIT,
    IMU_CMD_OP,
};

struct imu_command {
    uint8_t type;
    uint8_t op;
    int8_t orientation[9];
    struct imu_stream_config stream;
};

static const struct device *const i2c_bus = DEVICE_DT_GET(DT_ALIAS(imu_i2c));
static const struct gpio_dt_spec reset_gpio = GPIO_DT_SPEC_GET(DT_PATH(zephyr_user), imu_reset_gpios);
static const struct gpio_dt_spec int_gpio = GPIO_DT_SPEC_GET(DT_PATH(zephyr_user), imu_int_gpios);

K_MSGQ_DEFINE(imu_command_queue, sizeof(struct imu_command), 4, 4);
K_SEM_DEFINE(imu_wake_sem, 0, 1);
K_THREAD_STACK_DEFINE(imu_stack, IMU_THREAD_STACK_SIZE);

static struct k_thread imu_thread;
static struct gpio_callback int_callback;
static struct bhi360_dev bhy;
static uint8_t i2c_tx_buffer[IMU_RW_LEN + 1U]; /* RAM copy: TWIM DMA cannot read flash */
static uint8_t work_buffer[IMU_WORK_BUFFER_SIZE];
static struct imu_stream_config active_stream;

static struct k_spinlock status_lock;
static imu_status_t status = {
    .version = IMU_STATUS_VERSION,
    .state = IMU_STATE_BOOTING,
    .self_test_accel = IMU_SELF_TEST_NOT_RUN,
    .self_test_gyro = IMU_SELF_TEST_NOT_RUN,
};

#define STATUS_UPDATE(statement)                                \
    do {                                                        \
        k_spinlock_key_t key_ = k_spin_lock(&status_lock);      \
        statement;                                              \
        k_spin_unlock(&status_lock, key_);                      \
    } while (0)

/* ---------- Status helpers ---------- */

static void status_set_state(imu_state_t state)
{
    STATUS_UPDATE(status.state = (uint8_t)state);

    Board_Led(LED_IMU_READY, (state == IMU_STATE_READY) || (state == IMU_STATE_STREAMING));
    Board_Led(LED_STREAMING, (state == IMU_STATE_STREAMING) || (state == IMU_STATE_BUSY));
    Board_Led(LED_IMU_ERROR, state == IMU_STATE_ERROR);
    Imu_Ble_Notify_Status();
}

static void status_set_stage(imu_stage_t stage)
{
    STATUS_UPDATE(status.init_stage = (uint8_t)stage);
}

/* Record an API result plus the BHI360's own error register. Returns rslt. */
static int8_t status_result(int8_t rslt)
{
    uint8_t sensor_error = 0U;

    (void)bhi360_get_error_value(&sensor_error, &bhy);
    STATUS_UPDATE(status.last_result = rslt; status.sensor_error = sensor_error);

    return rslt;
}

void Imu_Get_Status(imu_status_t *out)
{
    STATUS_UPDATE(*out = status);
}

void Imu_Count_Records(uint32_t sent, uint32_t dropped)
{
    STATUS_UPDATE(status.records_sent += sent; status.records_dropped += dropped);
}

/* ---------- Bosch API glue ---------- */

static int8_t bhi_i2c_read(uint8_t reg_addr, uint8_t *reg_data, uint32_t length, void *intf_ptr)
{
    ARG_UNUSED(intf_ptr);

    return (i2c_write_read(i2c_bus, IMU_I2C_ADDR, &reg_addr, 1U, reg_data, length) == 0) ?
           BHI360_INTF_RET_SUCCESS : -1;
}

static int8_t bhi_i2c_write(uint8_t reg_addr, const uint8_t *reg_data, uint32_t length, void *intf_ptr)
{
    ARG_UNUSED(intf_ptr);

    if (length > IMU_RW_LEN) {
        return -1;
    }

    i2c_tx_buffer[0] = reg_addr;
    memcpy(&i2c_tx_buffer[1], reg_data, length);

    return (i2c_write(i2c_bus, i2c_tx_buffer, length + 1U, IMU_I2C_ADDR) == 0) ?
           BHI360_INTF_RET_SUCCESS : -1;
}

static void bhi_delay_us(uint32_t period_us, void *intf_ptr)
{
    ARG_UNUSED(intf_ptr);

    if (period_us >= 1000U) {
        k_usleep((int32_t)period_us);
    } else {
        k_busy_wait(period_us);
    }
}

static void int_handler(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);

    k_sem_give(&imu_wake_sem);
}

/* ---------- FIFO callbacks ---------- */

static void parse_xyz(const struct bhi360_fifo_parse_data_info *info, void *callback_ref)
{
    struct bhi360_event_data_xyz data;

    if (info->data_size != IMU_XYZ_EVENT_SIZE) {
        return;
    }

    bhi360_event_data_parse_xyz(info->data_ptr, &data);

    /* BHI360 timestamps count 1/64000 s; the low 32 bits wrap after ~18.6 h. */
    Imu_Ble_Push_Record((uint8_t)(uintptr_t)callback_ref, (uint32_t)*info->time_stamp,
                        data.x, data.y, data.z);
}

static void parse_event(const struct bhi360_fifo_parse_data_info *info, void *callback_ref)
{
    Imu_Ble_Push_Record((uint8_t)(uintptr_t)callback_ref, (uint32_t)*info->time_stamp, 0, 0, 0);
}

static void parse_meta(const struct bhi360_fifo_parse_data_info *info, void *callback_ref)
{
    ARG_UNUSED(callback_ref);

    if ((info->data_size < 3U) || (info->data_ptr[0] != BHI360_META_EVENT_SENSOR_STATUS)) {
        return;
    }

    uint8_t sensor = info->data_ptr[1];
    uint8_t accuracy = info->data_ptr[2];

    if (sensor == BHI360_SENSOR_ID_ACC) {
        STATUS_UPDATE(status.accuracy_accel = accuracy);
    } else if (sensor == BHI360_SENSOR_ID_GYRO) {
        STATUS_UPDATE(status.accuracy_gyro = accuracy);
    }

    if (status.state == IMU_STATE_STREAMING) {
        Imu_Ble_Push_Record(IMU_KIND_ACCURACY, (uint32_t)*info->time_stamp, sensor, accuracy, 0);
    }
}

static int8_t register_callbacks(void)
{
    static const struct {
        uint8_t sensor_id;
        uint8_t kind;
        bhi360_fifo_parse_callback_t callback;
    } table[] = {
        { BHI360_SENSOR_ID_ACC, IMU_KIND_ACCEL, parse_xyz },
        { BHI360_SENSOR_ID_GYRO, IMU_KIND_GYRO, parse_xyz },
        { BHI360_SENSOR_ID_GRA, IMU_KIND_GRAVITY, parse_xyz },
        { BHI360_SENSOR_ID_LACC, IMU_KIND_LINEAR_ACCEL, parse_xyz },
        { BHI360_SENSOR_ID_ANY_MOTION_LP_WU, IMU_KIND_ANY_MOTION, parse_event },
        { BHI360_SENSOR_ID_NO_MOTION_LP_WU, IMU_KIND_NO_MOTION, parse_event },
        { BHI360_SYS_ID_META_EVENT, 0U, parse_meta },
        { BHI360_SYS_ID_META_EVENT_WU, 0U, parse_meta },
    };
    int8_t rslt = BHI360_OK;

    for (size_t i = 0; (i < ARRAY_SIZE(table)) && (rslt == BHI360_OK); i++) {
        rslt = bhi360_register_fifo_parse_callback(table[i].sensor_id, table[i].callback,
                                                   (void *)(uintptr_t)table[i].kind, &bhy);
    }

    return rslt;
}

/* ---------- Calibration ---------- */

static void decode_orientation(const struct bhi360_system_param_phys_sensor_info *info, int8_t m[9])
{
    for (size_t i = 0; i < 9U; i++) {
        uint8_t byte = info->orientation_matrix[i / 2U];
        uint8_t nibble = (i % 2U) ? (byte >> 4) : (byte & 0x0FU);

        m[i] = (int8_t)(nibble << 4) >> 4; /* sign-extend 4 bits */
    }
}

static bool is_identity(const int8_t m[9])
{
    static const int8_t identity[9] = { 1, 0, 0, 0, 1, 0, 0, 0, 1 };

    return memcmp(m, identity, sizeof(identity)) == 0;
}

static int8_t set_orientation(const int8_t m[9])
{
    struct bhi360_system_param_orient_matrix matrix;
    int8_t rslt;

    memcpy(matrix.c, m, sizeof(matrix.c));
    rslt = bhi360_system_param_set_physical_sensor_info(BHI360_PHYS_SENSOR_ID_ACCELEROMETER, &matrix, &bhy);
    if (rslt == BHI360_OK) {
        rslt = bhi360_system_param_set_physical_sensor_info(BHI360_PHYS_SENSOR_ID_GYROSCOPE, &matrix, &bhy);
    }

    return rslt;
}

/* Read the active orientation and offsets back from the BHI360 into the status. */
static void refresh_calibration_status(void)
{
    struct bhi360_system_param_phys_sensor_info info = { 0 };
    bhi360_phy_sensor_ctrl_param_accel_fast_offset_calib accel = { 0 };
    bhi360_phy_sensor_ctrl_param_gyro_fast_offset_calib gyro = { 0 };
    struct imu_calibration stored;
    int8_t m[9] = { 0 };

    (void)bhi360_system_param_get_physical_sensor_info(BHI360_PHYS_SENSOR_ID_ACCELEROMETER, &info, &bhy);
    decode_orientation(&info, m);
    (void)bhi360_phy_sensor_ctrl_param_accel_get_foc_calibration(&accel, &bhy);
    (void)bhi360_phy_sensor_ctrl_param_gyro_get_foc_calibration(&gyro, &bhy);
    bool have_stored = Imu_Store_Load(&stored);

    STATUS_UPDATE(
        memcpy(status.orientation, m, sizeof(m));
        status.accel_offset[0] = accel.x_offset;
        status.accel_offset[1] = accel.y_offset;
        status.accel_offset[2] = accel.z_offset;
        status.gyro_offset[0] = gyro.x_offset;
        status.gyro_offset[1] = gyro.y_offset;
        status.gyro_offset[2] = gyro.z_offset;
        status.calib_flags = (status.calib_flags & (IMU_CAL_ACCEL_OFFSETS | IMU_CAL_GYRO_OFFSETS | IMU_CAL_GYRO_CRT)) |
                             (have_stored ? IMU_CAL_STORED : 0U) |
                             (is_identity(m) ? 0U : IMU_CAL_ORIENTATION));
}

static int8_t apply_stored_calibration(void)
{
    struct imu_calibration cal;
    int8_t rslt = BHI360_OK;
    uint8_t flags = 0U;

    if (!Imu_Store_Load(&cal)) {
        return BHI360_OK;
    }

    if (cal.flags & IMU_CAL_ORIENTATION) {
        rslt = set_orientation(cal.orientation);
    }
    if ((rslt == BHI360_OK) && (cal.flags & IMU_CAL_ACCEL_OFFSETS)) {
        const bhi360_phy_sensor_ctrl_param_accel_fast_offset_calib accel = {
            .x_offset = cal.accel_offset[0], .y_offset = cal.accel_offset[1], .z_offset = cal.accel_offset[2],
        };

        rslt = bhi360_phy_sensor_ctrl_param_accel_set_foc_calibration(&accel, &bhy);
        flags |= IMU_CAL_ACCEL_OFFSETS;
        k_msleep(10);
    }
    if ((rslt == BHI360_OK) && (cal.flags & IMU_CAL_GYRO_CRT)) {
        bhi360_phy_sensor_ctrl_param_gyro_crt_data crt = {
            .status = IMU_CRT_SUCCESS, .x = cal.gyro_crt[0], .y = cal.gyro_crt[1], .z = cal.gyro_crt[2],
        };

        rslt = bhi360_phy_sensor_ctrl_param_set_gyro_data(&crt, &bhy);
        flags |= IMU_CAL_GYRO_CRT;
        STATUS_UPDATE(memcpy(status.gyro_crt, cal.gyro_crt, sizeof(cal.gyro_crt)));
    }
    if ((rslt == BHI360_OK) && (cal.flags & IMU_CAL_GYRO_OFFSETS)) {
        const bhi360_phy_sensor_ctrl_param_gyro_fast_offset_calib gyro = {
            .x_offset = cal.gyro_offset[0], .y_offset = cal.gyro_offset[1], .z_offset = cal.gyro_offset[2],
        };

        rslt = bhi360_phy_sensor_ctrl_param_gyro_set_foc_calibration(&gyro, &bhy);
        flags |= IMU_CAL_GYRO_OFFSETS;
        k_msleep(10);
    }

    STATUS_UPDATE(status.calib_flags = flags);
    return rslt;
}

/* ---------- Bring-up ---------- */

static int imu_gpio_setup(void)
{
    int ret;

    if (!gpio_is_ready_dt(&reset_gpio) || !gpio_is_ready_dt(&int_gpio)) {
        return -ENODEV;
    }

    ret = gpio_pin_configure_dt(&int_gpio, GPIO_INPUT);
    if (ret < 0) {
        return ret;
    }

    gpio_init_callback(&int_callback, int_handler, BIT(int_gpio.pin));
    ret = gpio_add_callback_dt(&int_gpio, &int_callback);
    if (ret < 0) {
        return ret;
    }

    return gpio_pin_interrupt_configure_dt(&int_gpio, GPIO_INT_EDGE_TO_ACTIVE);
}

static int imu_hard_reset(void)
{
    /* RESETN is active low: assert, release, give the boot ROM time to start. */
    int ret = gpio_pin_configure_dt(&reset_gpio, GPIO_OUTPUT_ACTIVE);

    if (ret < 0) {
        return ret;
    }

    k_msleep(IMU_RESET_LOW_MS);
    ret = gpio_pin_set_dt(&reset_gpio, 0);
    k_msleep(IMU_RESET_BOOT_MS);

    return ret;
}

static int imu_boot(void)
{
    uint8_t product_id = 0U;
    uint8_t chip_id = 0U;
    uint8_t boot_status = 0U;
    uint16_t kernel_version = 0U;
    int8_t rslt;

    status_set_stage(IMU_STAGE_RESET_PIN);
    if (imu_hard_reset() < 0) {
        return -EIO;
    }

    status_set_stage(IMU_STAGE_BUS);
    if (!device_is_ready(i2c_bus)) {
        return -ENODEV;
    }

    status_set_stage(IMU_STAGE_API_INIT);
    rslt = bhi360_init(BHI360_I2C_INTERFACE, bhi_i2c_read, bhi_i2c_write, bhi_delay_us,
                       IMU_RW_LEN, NULL, &bhy);
    if (rslt != BHI360_OK) {
        return status_result(rslt);
    }

    status_set_stage(IMU_STAGE_CHIP_ID);
    rslt = bhi360_get_product_id(&product_id, &bhy);
    if (rslt == BHI360_OK) {
        rslt = bhi360_get_chip_id(&chip_id, &bhy);
    }
    STATUS_UPDATE(status.product_id = product_id; status.chip_id = chip_id);
    if (rslt != BHI360_OK) {
        return status_result(rslt);
    }
    if ((product_id != BHI360_PRODUCT_ID) || (chip_id != BHI360_CHIP_ID)) {
        return -ENODEV;
    }

    status_set_stage(IMU_STAGE_SOFT_RESET);
    rslt = bhi360_soft_reset(&bhy);
    if (rslt != BHI360_OK) {
        return status_result(rslt);
    }

    status_set_stage(IMU_STAGE_HOST_INTERFACE);
    /* Wake-up and non-wake-up FIFOs on; status and debug FIFOs off. Active high, level. */
    rslt = bhi360_set_host_interrupt_ctrl(BHI360_ICTL_DISABLE_STATUS_FIFO | BHI360_ICTL_DISABLE_DEBUG, &bhy);
    if (rslt == BHI360_OK) {
        rslt = bhi360_set_host_intf_ctrl(0U, &bhy);
    }
    if (rslt == BHI360_OK) {
        rslt = bhi360_get_boot_status(&boot_status, &bhy);
    }
    STATUS_UPDATE(status.boot_status = boot_status);
    if (rslt != BHI360_OK) {
        return status_result(rslt);
    }
    if ((boot_status & BHI360_BST_HOST_INTERFACE_READY) == 0U) {
        return -EBUSY;
    }

    status_set_stage(IMU_STAGE_UPLOAD);
    rslt = bhi360_upload_firmware_to_ram(bhi360_firmware_image, sizeof(bhi360_firmware_image), &bhy);
    if (status_result(rslt) != BHI360_OK) {
        return rslt;
    }

    status_set_stage(IMU_STAGE_BOOT);
    rslt = bhi360_boot_from_ram(&bhy);
    if (status_result(rslt) != BHI360_OK) {
        return rslt;
    }

    status_set_stage(IMU_STAGE_KERNEL);
    rslt = bhi360_get_kernel_version(&kernel_version, &bhy);
    (void)bhi360_get_boot_status(&boot_status, &bhy);
    STATUS_UPDATE(status.kernel_version = kernel_version; status.boot_status = boot_status);
    if (rslt != BHI360_OK) {
        return status_result(rslt);
    }
    if (kernel_version == 0U) {
        return -EIO;
    }

    rslt = register_callbacks();
    if (rslt != BHI360_OK) {
        return status_result(rslt);
    }

    /* Drain the meta events the new firmware posts at boot. */
    (void)bhi360_get_and_process_fifo(work_buffer, sizeof(work_buffer), &bhy);

    status_set_stage(IMU_STAGE_SENSOR_LIST);
    rslt = bhi360_update_virtual_sensor_list(&bhy);
    if (status_result(rslt) != BHI360_OK) {
        return rslt;
    }

    status_set_stage(IMU_STAGE_CALIBRATION);
    rslt = apply_stored_calibration();
    if (status_result(rslt) != BHI360_OK) {
        return rslt;
    }

    status_set_stage(IMU_STAGE_DONE);
    return 0;
}

/* ---------- Streaming ---------- */

static int8_t configure_sensor(uint8_t sensor_id, float rate_hz, uint32_t latency_ms)
{
    const struct bhi360_virtual_sensor_conf_param_conf conf = {
        .sample_rate = rate_hz,
        .latency = latency_ms,
    };

    return bhi360_virtual_sensor_conf_param_set_cfg(sensor_id, &conf, &bhy);
}

static int8_t configure_all(const struct imu_stream_config *cfg)
{
    float rate = (cfg != NULL) ? (float)cfg->rate_hz : 0.0f;
    float gravity = (cfg != NULL) ? (float)cfg->gravity_rate_hz : 0.0f;
    bool linear = (cfg != NULL) && (cfg->flags & IMU_STREAM_LINEAR_ACCEL);
    bool events = (cfg != NULL) && (cfg->flags & IMU_STREAM_MOTION_EVENTS);
    int8_t rslt = configure_sensor(BHI360_SENSOR_ID_ACC, rate, IMU_LATENCY_MS);

    if (rslt == BHI360_OK) {
        rslt = configure_sensor(BHI360_SENSOR_ID_GYRO, rate, IMU_LATENCY_MS);
    }
    if (rslt == BHI360_OK) {
        rslt = configure_sensor(BHI360_SENSOR_ID_LACC, linear ? rate : 0.0f, IMU_LATENCY_MS);
    }
    if (rslt == BHI360_OK) {
        rslt = configure_sensor(BHI360_SENSOR_ID_GRA, gravity, IMU_LATENCY_MS);
    }
    if (rslt == BHI360_OK) {
        rslt = configure_sensor(BHI360_SENSOR_ID_ANY_MOTION_LP_WU, events ? IMU_EVENT_RATE_HZ : 0.0f, 0U);
    }
    if (rslt == BHI360_OK) {
        rslt = configure_sensor(BHI360_SENSOR_ID_NO_MOTION_LP_WU, events ? IMU_EVENT_RATE_HZ : 0.0f, 0U);
    }

    return rslt;
}

static void read_back_config(void)
{
    struct bhi360_virtual_sensor_conf_param_conf accel = { 0 }, gyro = { 0 }, gravity = { 0 }, linear = { 0 };
    struct bhi360_system_param_phys_sensor_info accel_info = { 0 }, gyro_info = { 0 };

    (void)bhi360_virtual_sensor_conf_param_get_cfg(BHI360_SENSOR_ID_ACC, &accel, &bhy);
    (void)bhi360_virtual_sensor_conf_param_get_cfg(BHI360_SENSOR_ID_GYRO, &gyro, &bhy);
    (void)bhi360_virtual_sensor_conf_param_get_cfg(BHI360_SENSOR_ID_GRA, &gravity, &bhy);
    (void)bhi360_virtual_sensor_conf_param_get_cfg(BHI360_SENSOR_ID_LACC, &linear, &bhy);
    (void)bhi360_system_param_get_physical_sensor_info(BHI360_PHYS_SENSOR_ID_ACCELEROMETER, &accel_info, &bhy);
    (void)bhi360_system_param_get_physical_sensor_info(BHI360_PHYS_SENSOR_ID_GYROSCOPE, &gyro_info, &bhy);

    STATUS_UPDATE(
        status.accel_rate_hz = accel.sample_rate;
        status.gyro_rate_hz = gyro.sample_rate;
        status.gravity_rate_hz = gravity.sample_rate;
        status.linear_accel_rate_hz = linear.sample_rate;
        status.accel_range_g = accel_info.curr_range.u16_val;
        status.gyro_range_dps = gyro_info.curr_range.u16_val);
}

static void stream_start(const struct imu_stream_config *cfg)
{
    int8_t rslt = bhi360_set_virt_sensor_range(BHI360_SENSOR_ID_ACC, cfg->accel_range_g, &bhy);

    if (rslt == BHI360_OK) {
        rslt = bhi360_set_virt_sensor_range(BHI360_SENSOR_ID_GYRO, cfg->gyro_range_dps, &bhy);
    }
    if (rslt == BHI360_OK) {
        rslt = configure_all(cfg);
    }

    (void)status_result(rslt);
    active_stream = *cfg;
    read_back_config();
    Imu_Ble_Stream_Reset();
    status_set_state((rslt == BHI360_OK) ? IMU_STATE_STREAMING : IMU_STATE_READY);
}

static void sensors_off(void)
{
    (void)status_result(configure_all(NULL));
    (void)bhi360_get_and_process_fifo(work_buffer, sizeof(work_buffer), &bhy);
    Imu_Ble_Flush();
    read_back_config();
}

static void stream_stop(void)
{
    sensors_off();
    status_set_state(IMU_STATE_READY);
}

/* ---------- Calibration and test operations ---------- */

static int8_t op_self_test(void)
{
    struct bhi360_self_test_resp accel = { .test_status = IMU_SELF_TEST_NOT_RUN };
    struct bhi360_self_test_resp gyro = { .test_status = IMU_SELF_TEST_NOT_RUN };
    int8_t rslt = bhi360_perform_self_test(BHI360_PHYS_SENSOR_ID_ACCELEROMETER, &accel, &bhy);

    if (rslt == BHI360_OK) {
        rslt = bhi360_perform_self_test(BHI360_PHYS_SENSOR_ID_GYROSCOPE, &gyro, &bhy);
    }
    STATUS_UPDATE(status.self_test_accel = accel.test_status; status.self_test_gyro = gyro.test_status);

    if ((rslt == BHI360_OK) && ((accel.test_status != BHI360_ST_PASSED) || (gyro.test_status != BHI360_ST_PASSED))) {
        return -EIO;
    }

    return rslt;
}

/*
 * FOC answers through the status channel. Anything already waiting there (a reply or a
 * meta event left over from switching sensors off) is read instead of the FOC result,
 * and the API reports BHI360_E_TIMEOUT. Empty the FIFO and status channel first.
 */
static void drain_pending(void)
{
    for (int i = 0; i < 16; i++) {
        uint8_t ist = 0;
        uint16_t code = 0;
        uint32_t len = 0;

        if (bhi360_hif_get_interrupt_status(&ist, &bhy.hif) != BHI360_OK) {
            return;
        }
        if ((ist & (BHI360_IST_MASK_FIFO_W | BHI360_IST_MASK_FIFO_NW)) != 0U) {
            (void)bhi360_get_and_process_fifo(work_buffer, sizeof(work_buffer), &bhy);
        }
        if ((ist & BHI360_IST_MASK_STATUS) != 0U) {
            (void)bhi360_hif_get_status_fifo(&code, work_buffer, sizeof(work_buffer), &len, &bhy.hif);
        }
        if ((ist & (BHI360_IST_MASK_FIFO_W | BHI360_IST_MASK_FIFO_NW | BHI360_IST_MASK_STATUS)) == 0U) {
            return;
        }
    }
}

static int8_t perform_foc(uint8_t sensor_id, struct bhi360_foc_resp *resp)
{
    int8_t rslt = BHI360_E_TIMEOUT;

    for (int attempt = 0; (attempt < 3) && (rslt == BHI360_E_TIMEOUT); attempt++) {
        k_msleep(100);
        drain_pending();
        rslt = bhi360_perform_foc(sensor_id, resp, &bhy);
    }

    return rslt;
}

static int8_t op_accel_foc(void)
{
    struct bhi360_foc_resp resp = { 0 };
    int8_t rslt = perform_foc(BHI360_PHYS_SENSOR_ID_ACCELEROMETER, &resp);

    if ((rslt == BHI360_OK) && (resp.foc_status != IMU_FOC_SUCCESS)) {
        return -EIO;
    }
    if (rslt == BHI360_OK) {
        STATUS_UPDATE(status.calib_flags |= IMU_CAL_ACCEL_OFFSETS);
    }

    return rslt;
}

static int8_t op_gyro_cal(void)
{
    bhi360_phy_sensor_ctrl_param_gyro_crt_data crt = { 0 };
    struct bhi360_foc_resp resp = { 0 };
    int8_t rslt;

    k_msleep(100);
    drain_pending();
    rslt = bhi360_phy_sensor_ctrl_param_gyro_start_comp_retrim(&bhy);

    if (rslt == BHI360_OK) {
        rslt = bhi360_phy_sensor_ctrl_param_gyro_get_crt_data(&crt, &bhy);
    }
    STATUS_UPDATE(
        status.gyro_crt_status = crt.status;
        status.gyro_crt[0] = crt.x;
        status.gyro_crt[1] = crt.y;
        status.gyro_crt[2] = crt.z);
    if ((rslt == BHI360_OK) && (crt.status != IMU_CRT_SUCCESS)) {
        return -EIO;
    }
    if (rslt == BHI360_OK) {
        STATUS_UPDATE(status.calib_flags |= IMU_CAL_GYRO_CRT);
        rslt = perform_foc(BHI360_PHYS_SENSOR_ID_GYROSCOPE, &resp);
    }
    if ((rslt == BHI360_OK) && (resp.foc_status != IMU_FOC_SUCCESS)) {
        return -EIO;
    }
    if (rslt == BHI360_OK) {
        STATUS_UPDATE(status.calib_flags |= IMU_CAL_GYRO_OFFSETS);
    }

    return rslt;
}

static int op_save(void)
{
    struct imu_calibration cal = {
        .magic = IMU_CAL_MAGIC,
        .version = IMU_CAL_VERSION,
    };

    refresh_calibration_status();
    STATUS_UPDATE(
        memcpy(cal.orientation, status.orientation, sizeof(cal.orientation));
        memcpy(cal.accel_offset, status.accel_offset, sizeof(cal.accel_offset));
        memcpy(cal.gyro_offset, status.gyro_offset, sizeof(cal.gyro_offset));
        memcpy(cal.gyro_crt, status.gyro_crt, sizeof(cal.gyro_crt));
        cal.flags = status.calib_flags & (IMU_CAL_ACCEL_OFFSETS | IMU_CAL_GYRO_OFFSETS | IMU_CAL_GYRO_CRT));
    if (!is_identity(cal.orientation)) {
        cal.flags |= IMU_CAL_ORIENTATION;
    }

    return Imu_Store_Save(&cal);
}

static void imu_bring_up(void);

static void run_op(const struct imu_command *cmd)
{
    bool was_streaming = (status.state == IMU_STATE_STREAMING);
    int result;

    if ((status.state != IMU_STATE_READY) && !was_streaming) {
        STATUS_UPDATE(status.op = cmd->op; status.op_result = -EAGAIN);
        Imu_Ble_Notify_Status();
        return;
    }

    if (was_streaming) {
        sensors_off();
    }
    STATUS_UPDATE(status.op = cmd->op; status.op_result = IMU_OP_RESULT_RUNNING);
    status_set_state(IMU_STATE_BUSY);

    switch (cmd->op) {
    case IMU_OP_SELF_TEST:
        result = op_self_test();
        break;
    case IMU_OP_ACCEL_FOC:
        result = op_accel_foc();
        break;
    case IMU_OP_GYRO_CAL:
        result = op_gyro_cal();
        break;
    case IMU_OP_SAVE:
        result = op_save();
        break;
    case IMU_OP_CLEAR:
        result = Imu_Store_Clear();
        if (result == 0) {
            /* Reload the IMU firmware so the chip's default axes and offsets return. */
            STATUS_UPDATE(status.calib_flags = 0U);
            imu_bring_up();
            STATUS_UPDATE(status.op = cmd->op; status.op_result = 0);
            Imu_Ble_Notify_Status();
            return;
        }
        break;
    case IMU_OP_ORIENTATION:
        result = set_orientation(cmd->orientation);
        break;
    default:
        result = -EINVAL;
        break;
    }

    if ((result != 0) && (result >= INT8_MIN)) {
        (void)status_result((int8_t)result);
    }
    refresh_calibration_status();
    STATUS_UPDATE(status.op_result = (int8_t)CLAMP(result, INT8_MIN, 0));
    status_set_state(IMU_STATE_READY);
}

static void imu_bring_up(void)
{
    int ret;

    status_set_state(IMU_STATE_BOOTING);
    ret = imu_boot();
    if (ret != 0) {
        STATUS_UPDATE(if (status.last_result == 0) { status.last_result = (int8_t)ret; });
        status_set_state(IMU_STATE_ERROR);
        return;
    }

    refresh_calibration_status();
    read_back_config();
    status_set_state(IMU_STATE_READY);
}

static void handle_command(const struct imu_command *cmd)
{
    uint8_t state = status.state;

    switch (cmd->type) {
    case IMU_CMD_START:
        if ((state == IMU_STATE_READY) || (state == IMU_STATE_STREAMING)) {
            stream_start(&cmd->stream);
        }
        break;
    case IMU_CMD_STOP:
        if (state == IMU_STATE_STREAMING) {
            stream_stop();
        }
        break;
    case IMU_CMD_REINIT:
        imu_bring_up();
        break;
    case IMU_CMD_OP:
        run_op(cmd);
        break;
    default:
        break;
    }
}

static void imu_thread_entry(void *arg1, void *arg2, void *arg3)
{
    struct imu_command cmd;

    ARG_UNUSED(arg1);
    ARG_UNUSED(arg2);
    ARG_UNUSED(arg3);

    (void)Imu_Store_Init();

    if (imu_gpio_setup() < 0) {
        status_set_stage(IMU_STAGE_RESET_PIN);
        status_set_state(IMU_STATE_ERROR);
    } else {
        imu_bring_up();
    }

    for (;;) {
        /* Wake on HIRQ, on a command, or every IMU_POLL_MS in case an edge was missed. */
        (void)k_sem_take(&imu_wake_sem, K_MSEC(IMU_POLL_MS));

        while (k_msgq_get(&imu_command_queue, &cmd, K_NO_WAIT) == 0) {
            handle_command(&cmd);
        }

        /* HIRQ stays high while the FIFO holds data: keep reading until it drops. */
        while (status.state == IMU_STATE_STREAMING) {
            int8_t rslt = bhi360_get_and_process_fifo(work_buffer, sizeof(work_buffer), &bhy);

            if (rslt != BHI360_OK) {
                (void)status_result(rslt);
            }
            Imu_Ble_Flush();

            if ((rslt != BHI360_OK) || (gpio_pin_get_dt(&int_gpio) <= 0)) {
                break;
            }
        }
    }
}

/* ---------- Public API ---------- */

static void post_command(const struct imu_command *cmd)
{
    if (k_msgq_put(&imu_command_queue, cmd, K_NO_WAIT) == 0) {
        k_sem_give(&imu_wake_sem);
    }
}

void Imu_Request_Start(const struct imu_stream_config *config)
{
    struct imu_command cmd = { .type = IMU_CMD_START, .stream = *config };

    post_command(&cmd);
}

void Imu_Request_Stop(void)
{
    const struct imu_command cmd = { .type = IMU_CMD_STOP };

    post_command(&cmd);
}

void Imu_Request_Reinit(void)
{
    const struct imu_command cmd = { .type = IMU_CMD_REINIT };

    post_command(&cmd);
}

void Imu_Request_Op(imu_op_t op, const int8_t orientation[9])
{
    struct imu_command cmd = { .type = IMU_CMD_OP, .op = (uint8_t)op };

    if (orientation != NULL) {
        memcpy(cmd.orientation, orientation, sizeof(cmd.orientation));
    }
    post_command(&cmd);
}

int Imu_Init(void)
{
    (void)k_thread_create(&imu_thread, imu_stack, K_THREAD_STACK_SIZEOF(imu_stack),
                          imu_thread_entry, NULL, NULL, NULL,
                          IMU_THREAD_PRIORITY, 0, K_NO_WAIT);
    k_thread_name_set(&imu_thread, "imu");

    return 0;
}
