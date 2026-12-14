#ifndef BLE_IMU_H
#define BLE_IMU_H

/*
 * OpenGUT IMU GATT service (128-bit UUIDs 4f4701xx-7e2b-4c5e-9b3a-2d6f70656e47), next
 * to the main OpenGUT service. Same layout as the IMU test app, so the PC viewer works
 * with both:
 *   0101 service
 *   0102 Data     notify       [u8 seq][u8 count] + count x [u8 kind][u32 ticks][i16 x][i16 y][i16 z]
 *   0103 Control  write        opcodes below
 *   0104 Status   read/notify  imu_status_t (imu.h), every second and on changes
 *
 * Control opcodes:
 *   01 [u16 rate][u16 accel g][u16 gyro dps][u16 gravity Hz][u8 flags]  live view on
 *      (short forms: 01 alone = config.json settings; 01 + 6 bytes = rate and ranges)
 *      While recording, the live view shows the recording's settings.
 *   02 live view off           03 reload the IMU firmware
 *   10 self-test   11 accel offsets   12 gyro calibration   13 save   14 clear
 *   15 [9 x i8]    axis remap matrix, row-major, entries -1/0/1
 * Calibration (10-15) is refused while recording.
 */

#define BLE_IMU_PACKET_HEADER_SIZE 2U
#define BLE_IMU_RECORD_SIZE 11U
#define BLE_IMU_MAX_RECORDS 22U /* 2 + 22 * 11 = 244 bytes fits a 247-byte MTU */

#define BLE_IMU_OP_START 0x01U
#define BLE_IMU_OP_STOP 0x02U
#define BLE_IMU_OP_REINIT 0x03U
#define BLE_IMU_OP_SELF_TEST 0x10U
#define BLE_IMU_OP_ACCEL_FOC 0x11U
#define BLE_IMU_OP_GYRO_CAL 0x12U
#define BLE_IMU_OP_SAVE 0x13U
#define BLE_IMU_OP_CLEAR 0x14U
#define BLE_IMU_OP_ORIENTATION 0x15U

/* Call after Imu_Init and bt_enable. */
int Ble_Imu_Init(void);

#endif /* BLE_IMU_H */
