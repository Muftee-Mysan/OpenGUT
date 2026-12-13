/*
 * OpenGUT IMU test (v3 PCB): BHI360 accelerometer + gyroscope streamed over BLE.
 * Connect with Software/imu_viewer. LEDs: 1 IMU ready, 2 streaming, 3 IMU error,
 * 4 computer connected. All four flash once at power-up.
 */

#include <zephyr/kernel.h>

#include "board.h"
#include "imu.h"
#include "imu_ble.h"

int main(void)
{
    int ret = Board_Init();

    if (ret < 0) {
        return ret;
    }

    for (uint8_t led = 1U; led <= 4U; led++) {
        Board_Led(led, true);
    }
    k_msleep(300);
    for (uint8_t led = 1U; led <= 4U; led++) {
        Board_Led(led, false);
    }

    ret = Imu_Ble_Init();
    if (ret < 0) {
        Board_Led(LED_IMU_ERROR, true);
        return ret;
    }

    return Imu_Init();
}
