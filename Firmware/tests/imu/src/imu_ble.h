#ifndef IMU_BLE_H
#define IMU_BLE_H

#include <stdint.h>

/*
 * IMU service (UUID base shared with the main OpenGUT service, ids 0x01xx):
 *   4f470101-...  service
 *   4f470102-...  data     notify  [u8 seq][u8 count] + count x record
 *                          record (11 B): [u8 kind 0=accel 1=gyro][u32 time, 1/64000 s][i16 x][i16 y][i16 z]
 *   4f470103-...  control  write   [0x01] start (defaults) | [0x01][u16 rate Hz][u16 accel g][u16 gyro dps]
 *                                  [0x02] stop | [0x03] re-run IMU bring-up
 *   4f470104-...  status   read/notify  imu_status_t (imu.h), notified every second and on change
 * Raw values: g = raw * accel_range_g / 32768, deg/s = raw * gyro_range_dps / 32768.
 */

#define IMU_BLE_PACKET_HEADER_SIZE 2U
#define IMU_BLE_RECORD_SIZE 11U
#define IMU_BLE_MAX_RECORDS 22U /* 2 + 22 * 11 = 244 bytes fits a 247-byte MTU */

#define IMU_OP_START 0x01U
#define IMU_OP_STOP 0x02U
#define IMU_OP_REINIT 0x03U

int Imu_Ble_Init(void);
void Imu_Ble_Push_Record(uint8_t kind, uint32_t timestamp, int16_t x, int16_t y, int16_t z);
void Imu_Ble_Flush(void);
void Imu_Ble_Stream_Reset(void);
void Imu_Ble_Notify_Status(void);

#endif
