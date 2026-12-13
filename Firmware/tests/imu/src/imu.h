#ifndef IMU_H
#define IMU_H

#include <stdint.h>
#include <zephyr/toolchain.h>

/* Record kinds in the BLE data stream */
#define IMU_KIND_ACCEL 0U
#define IMU_KIND_GYRO 1U

#define IMU_DEFAULT_RATE_HZ 200U
#define IMU_DEFAULT_ACCEL_RANGE_G 8U
#define IMU_DEFAULT_GYRO_RANGE_DPS 2000U

typedef enum {
    IMU_STATE_BOOTING = 0,   /* bring-up in progress */
    IMU_STATE_READY = 1,     /* firmware running, sensors off */
    IMU_STATE_STREAMING = 2, /* accel + gyro on */
    IMU_STATE_ERROR = 3,     /* bring-up failed at init_stage */
} imu_state_t;

/* Bring-up steps, reported in imu_status_t.init_stage */
typedef enum {
    IMU_STAGE_RESET_PIN = 1,
    IMU_STAGE_BUS = 2,
    IMU_STAGE_API_INIT = 3,
    IMU_STAGE_CHIP_ID = 4,
    IMU_STAGE_SOFT_RESET = 5,
    IMU_STAGE_HOST_INTERFACE = 6,
    IMU_STAGE_UPLOAD = 7,
    IMU_STAGE_BOOT = 8,
    IMU_STAGE_KERNEL = 9,
    IMU_STAGE_SENSOR_LIST = 10,
    IMU_STAGE_DONE = 11,
} imu_stage_t;

/* Status characteristic payload (little endian, version 1) */
typedef struct __packed {
    uint8_t version;
    uint8_t state;          /* imu_state_t */
    uint8_t init_stage;     /* imu_stage_t reached (or failed at) */
    int8_t last_result;     /* Bosch API result or -errno, 0 = ok */
    uint8_t sensor_error;   /* BHI360 error register (0x2E) */
    uint8_t product_id;     /* 0x89 */
    uint8_t chip_id;        /* 0x7A */
    uint8_t boot_status;
    uint16_t kernel_version;
    uint16_t accel_range_g;
    uint16_t gyro_range_dps;
    float accel_rate_hz;    /* actual output data rate */
    float gyro_rate_hz;
    uint32_t records_sent;
    uint32_t records_dropped;
} imu_status_t;

#define IMU_STATUS_VERSION 1U

int Imu_Init(void);
void Imu_Request_Start(uint16_t rate_hz, uint16_t accel_range_g, uint16_t gyro_range_dps);
void Imu_Request_Stop(void);
void Imu_Request_Reinit(void);
void Imu_Get_Status(imu_status_t *status);
void Imu_Count_Records(uint32_t sent, uint32_t dropped);

#endif
