/*
 * BHI360 bring-up and streaming for the OpenGUT v3 PCB.
 *
 * The BHI360 has no flash on this board (boot status 0x18 = no flash, host
 * interface ready), so every power-up uploads Bosch's bsxsam firmware image
 * (~88 KB) to its RAM over I2C, boots it, then enables the corrected
 * accelerometer (sensor 4) and gyroscope (sensor 13). Samples arrive in the
 * BHI360 FIFO; HIRQ (P1.06) signals data and imu_ble.c packs them for BLE.
 *
 * All I2C traffic happens on the IMU thread. BLE callbacks only post commands.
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
#include "bhi360_system_param.h"
#include "bhi360_virtual_sensor_conf_param.h"
#include "Bosch_Shuttle3_BHI360_bsxsam.fw.h"

#include "board.h"
#include "imu.h"
#include "imu_ble.h"

#define IMU_I2C_ADDR 0x28U
#define IMU_RW_LEN 256U              /* largest single I2C read/write the API issues */
#define IMU_WORK_BUFFER_SIZE 2048U   /* FIFO parse buffer */
#define IMU_THREAD_STACK_SIZE 3072
#define IMU_THREAD_PRIORITY K_PRIO_PREEMPT(5)
#define IMU_POLL_MS 50               /* FIFO read even without HIRQ (missed edge guard) */
#define IMU_LATENCY_MS 20U           /* let the BHI360 batch ~20 ms of samples per interrupt */
#define IMU_RESET_LOW_MS 5
#define IMU_RESET_BOOT_MS 50
#define IMU_ACCEL_EVENT_SIZE 7U      /* sensor ID + 3 x int16 */

enum imu_command_type {
    IMU_CMD_START,
    IMU_CMD_STOP,
    IMU_CMD_REINIT,
};

struct imu_command {
    uint8_t type;
    uint16_t rate_hz;
    uint16_t accel_range_g;
    uint16_t gyro_range_dps;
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

static struct k_spinlock status_lock;
static imu_status_t status = {
    .version = IMU_STATUS_VERSION,
    .state = IMU_STATE_BOOTING,
};

/* ---------- Status helpers ---------- */

static void status_set_state(imu_state_t state)
{
    k_spinlock_key_t key = k_spin_lock(&status_lock);

    status.state = (uint8_t)state;
    k_spin_unlock(&status_lock, key);

    Board_Led(LED_IMU_READY, (state == IMU_STATE_READY) || (state == IMU_STATE_STREAMING));
    Board_Led(LED_STREAMING, state == IMU_STATE_STREAMING);
    Board_Led(LED_IMU_ERROR, state == IMU_STATE_ERROR);
    Imu_Ble_Notify_Status();
}

static void status_set_stage(imu_stage_t stage)
{
    k_spinlock_key_t key = k_spin_lock(&status_lock);

    status.init_stage = (uint8_t)stage;
    k_spin_unlock(&status_lock, key);
}

/* Record an API result plus the BHI360's own error register. Returns rslt. */
static int8_t status_result(int8_t rslt)
{
    uint8_t sensor_error = 0U;

    (void)bhi360_get_error_value(&sensor_error, &bhy);

    k_spinlock_key_t key = k_spin_lock(&status_lock);

    status.last_result = rslt;
    status.sensor_error = sensor_error;
    k_spin_unlock(&status_lock, key);

    return rslt;
}

void Imu_Get_Status(imu_status_t *out)
{
    k_spinlock_key_t key = k_spin_lock(&status_lock);

    *out = status;
    k_spin_unlock(&status_lock, key);
}

void Imu_Count_Records(uint32_t sent, uint32_t dropped)
{
    k_spinlock_key_t key = k_spin_lock(&status_lock);

    status.records_sent += sent;
    status.records_dropped += dropped;
    k_spin_unlock(&status_lock, key);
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

static void parse_xyz(const struct bhi360_fifo_parse_data_info *info, void *callback_ref)
{
    struct bhi360_event_data_xyz data;

    if (info->data_size != IMU_ACCEL_EVENT_SIZE) {
        return;
    }

    bhi360_event_data_parse_xyz(info->data_ptr, &data);

    /* BHI360 timestamps count 1/64000 s; the low 32 bits wrap after ~18.6 h. */
    Imu_Ble_Push_Record((uint8_t)(uintptr_t)callback_ref,
                        (uint32_t)*info->time_stamp,
                        data.x, data.y, data.z);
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
    k_spinlock_key_t key;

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
    key = k_spin_lock(&status_lock);
    status.product_id = product_id;
    status.chip_id = chip_id;
    k_spin_unlock(&status_lock, key);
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
    key = k_spin_lock(&status_lock);
    status.boot_status = boot_status;
    k_spin_unlock(&status_lock, key);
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
    key = k_spin_lock(&status_lock);
    status.kernel_version = kernel_version;
    status.boot_status = boot_status;
    k_spin_unlock(&status_lock, key);
    if (rslt != BHI360_OK) {
        return status_result(rslt);
    }
    if (kernel_version == 0U) {
        return -EIO;
    }

    rslt = bhi360_register_fifo_parse_callback(BHI360_SENSOR_ID_ACC, parse_xyz,
                                               (void *)(uintptr_t)IMU_KIND_ACCEL, &bhy);
    if (rslt == BHI360_OK) {
        rslt = bhi360_register_fifo_parse_callback(BHI360_SENSOR_ID_GYRO, parse_xyz,
                                                   (void *)(uintptr_t)IMU_KIND_GYRO, &bhy);
    }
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

    status_set_stage(IMU_STAGE_DONE);
    return 0;
}

/* ---------- Streaming control ---------- */

static int8_t imu_configure(float rate_hz, uint32_t latency_ms)
{
    struct bhi360_virtual_sensor_conf_param_conf conf = {
        .sample_rate = rate_hz,
        .latency = latency_ms,
    };
    int8_t rslt = bhi360_virtual_sensor_conf_param_set_cfg(BHI360_SENSOR_ID_ACC, &conf, &bhy);

    if (rslt == BHI360_OK) {
        rslt = bhi360_virtual_sensor_conf_param_set_cfg(BHI360_SENSOR_ID_GYRO, &conf, &bhy);
    }

    return rslt;
}

static void imu_read_back_config(void)
{
    struct bhi360_virtual_sensor_conf_param_conf accel_conf = { 0 };
    struct bhi360_virtual_sensor_conf_param_conf gyro_conf = { 0 };
    struct bhi360_system_param_phys_sensor_info accel_info = { 0 };
    struct bhi360_system_param_phys_sensor_info gyro_info = { 0 };

    (void)bhi360_virtual_sensor_conf_param_get_cfg(BHI360_SENSOR_ID_ACC, &accel_conf, &bhy);
    (void)bhi360_virtual_sensor_conf_param_get_cfg(BHI360_SENSOR_ID_GYRO, &gyro_conf, &bhy);
    (void)bhi360_system_param_get_physical_sensor_info(BHI360_PHYS_SENSOR_ID_ACCELEROMETER, &accel_info, &bhy);
    (void)bhi360_system_param_get_physical_sensor_info(BHI360_PHYS_SENSOR_ID_GYROSCOPE, &gyro_info, &bhy);

    k_spinlock_key_t key = k_spin_lock(&status_lock);

    status.accel_rate_hz = accel_conf.sample_rate;
    status.gyro_rate_hz = gyro_conf.sample_rate;
    status.accel_range_g = accel_info.curr_range.u16_val;
    status.gyro_range_dps = gyro_info.curr_range.u16_val;
    k_spin_unlock(&status_lock, key);
}

static void imu_stream_start(const struct imu_command *cmd)
{
    int8_t rslt;

    rslt = bhi360_set_virt_sensor_range(BHI360_SENSOR_ID_ACC, cmd->accel_range_g, &bhy);
    if (rslt == BHI360_OK) {
        rslt = bhi360_set_virt_sensor_range(BHI360_SENSOR_ID_GYRO, cmd->gyro_range_dps, &bhy);
    }
    if (rslt == BHI360_OK) {
        rslt = imu_configure((float)cmd->rate_hz, IMU_LATENCY_MS);
    }

    (void)status_result(rslt);
    imu_read_back_config();
    Imu_Ble_Stream_Reset();
    status_set_state((rslt == BHI360_OK) ? IMU_STATE_STREAMING : IMU_STATE_READY);
}

static void imu_stream_stop(void)
{
    (void)status_result(imu_configure(0.0f, 0U));
    (void)bhi360_get_and_process_fifo(work_buffer, sizeof(work_buffer), &bhy);
    Imu_Ble_Flush();
    imu_read_back_config();
    status_set_state(IMU_STATE_READY);
}

static void imu_bring_up(void)
{
    int ret;

    status_set_state(IMU_STATE_BOOTING);
    ret = imu_boot();
    if (ret != 0) {
        k_spinlock_key_t key = k_spin_lock(&status_lock);

        if (status.last_result == 0) {
            status.last_result = (int8_t)ret;
        }
        k_spin_unlock(&status_lock, key);
        status_set_state(IMU_STATE_ERROR);
        return;
    }

    imu_read_back_config();
    status_set_state(IMU_STATE_READY);
}

static void imu_handle_command(const struct imu_command *cmd)
{
    uint8_t state = status.state;

    switch (cmd->type) {
    case IMU_CMD_START:
        if ((state == IMU_STATE_READY) || (state == IMU_STATE_STREAMING)) {
            imu_stream_start(cmd);
        }
        break;
    case IMU_CMD_STOP:
        if (state == IMU_STATE_STREAMING) {
            imu_stream_stop();
        }
        break;
    case IMU_CMD_REINIT:
        imu_bring_up();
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
            imu_handle_command(&cmd);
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

void Imu_Request_Start(uint16_t rate_hz, uint16_t accel_range_g, uint16_t gyro_range_dps)
{
    const struct imu_command cmd = {
        .type = IMU_CMD_START,
        .rate_hz = rate_hz,
        .accel_range_g = accel_range_g,
        .gyro_range_dps = gyro_range_dps,
    };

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

int Imu_Init(void)
{
    (void)k_thread_create(&imu_thread, imu_stack, K_THREAD_STACK_SIZEOF(imu_stack),
                          imu_thread_entry, NULL, NULL, NULL,
                          IMU_THREAD_PRIORITY, 0, K_NO_WAIT);
    k_thread_name_set(&imu_thread, "imu");

    return 0;
}
