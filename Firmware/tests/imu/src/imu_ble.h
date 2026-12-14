#ifndef IMU_BLE_H
#define IMU_BLE_H

#include <stdint.h>

/*
 * IMU service (UUID base shared with the main OpenGUT service, ids 0x01xx):
 *   4f470101-...  service
 *   4f470102-...  data     notify  [u8 seq][u8 count] + count x record
 *                          record (11 B): [u8 kind][u32 time, 1/64000 s][i16 x][i16 y][i16 z]
 *                          kinds: see IMU_KIND_* in imu.h
 *   4f470103-...  control  write
 *        01                                   start, defaults (100 Hz, 4 g, 250 dps, gravity 50 Hz, all on)
 *        01 [u16 Hz][u16 g][u16 dps]          start (gravity = min(rate, 50) Hz, all on)
 *        01 [u16 Hz][u16 g][u16 dps][u16 gravity Hz][u8 flags]   flags: IMU_STREAM_*
 *        02 stop | 03 re-run IMU bring-up
 *        10 self-test | 11 accel offsets (FOC) | 12 gyro re-trim + offsets
 *        13 save calibration to flash | 14 clear saved calibration
 *        15 [9 x i8] axis remap, row-major, values -1/0/1 (out = M * chip)
 *   4f470104-...  status   read/notify  imu_status_t (imu.h), notified every second and on change
 * Raw values: g = raw * accel_range_g / 32768, deg/s = raw * gyro_range_dps / 32768.
 */

#define IMU_BLE_PACKET_HEADER_SIZE 2U
#define IMU_BLE_RECORD_SIZE 11U
#define IMU_BLE_MAX_RECORDS 22U /* 2 + 22 * 11 = 244 bytes fits a 247-byte MTU */

#define IMU_BLE_OP_START 0x01U
#define IMU_BLE_OP_STOP 0x02U
#define IMU_BLE_OP_REINIT 0x03U
#define IMU_BLE_OP_SELF_TEST 0x10U
#define IMU_BLE_OP_ACCEL_FOC 0x11U
#define IMU_BLE_OP_GYRO_CAL 0x12U
#define IMU_BLE_OP_SAVE 0x13U
#define IMU_BLE_OP_CLEAR 0x14U
#define IMU_BLE_OP_ORIENTATION 0x15U

int Imu_Ble_Init(void);
void Imu_Ble_Push_Record(uint8_t kind, uint32_t timestamp, int16_t x, int16_t y, int16_t z);
void Imu_Ble_Flush(void);
void Imu_Ble_Stream_Reset(void);
void Imu_Ble_Notify_Status(void);

#endif
