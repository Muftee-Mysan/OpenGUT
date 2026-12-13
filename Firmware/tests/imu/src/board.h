#ifndef BOARD_H
#define BOARD_H

#include <stdbool.h>
#include <stdint.h>

/* LED roles in the IMU test */
#define LED_IMU_READY 1U   /* BHI360 firmware loaded and running */
#define LED_STREAMING 2U   /* accel + gyro enabled */
#define LED_IMU_ERROR 3U   /* bring-up failed: read the status characteristic */
#define LED_BLE 4U         /* a computer is connected */

int Board_Init(void);
void Board_Led(uint8_t led_number, bool on);

#endif
