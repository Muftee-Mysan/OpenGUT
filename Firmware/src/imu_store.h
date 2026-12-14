#ifndef IMU_STORE_H
#define IMU_STORE_H

#include <stdbool.h>
#include <stdint.h>

/*
 * IMU calibration kept in the nRF flash (Zephyr settings, key "imu/cal").
 * The BHI360 forgets everything at power-off, so this is applied after every
 * firmware upload. It survives firmware updates (the settings partition at the
 * end of flash is not in the hex) but not a full chip erase.
 */
#define IMU_CAL_MAGIC 0x494D5543U /* "IMUC" */
#define IMU_CAL_VERSION 1U

struct imu_calibration {
    uint32_t magic;
    uint16_t version;
    uint16_t flags;           /* IMU_CAL_* (imu.h) for the fields that are valid */
    int8_t orientation[9];    /* row-major, out = M * chip */
    uint8_t gyro_crt[3];
    int16_t accel_offset[3];
    int16_t gyro_offset[3];
};

int Imu_Store_Init(void);
bool Imu_Store_Load(struct imu_calibration *calibration);
int Imu_Store_Save(const struct imu_calibration *calibration);
int Imu_Store_Clear(void);

#endif
