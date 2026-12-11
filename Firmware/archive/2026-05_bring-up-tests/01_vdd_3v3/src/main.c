#include <zephyr/kernel.h>

#include "test_led.h"
#include "test_power.h"

int main(void)
{
    int ret = test_power_configure_vdd_3v3();

    if (ret == 0) {
        while (1) {
            (void)test_led_blink(1U, 500U, 500U, 1U);
        }
    }

    while (1) {
        (void)test_led_blink(4U, 150U, 150U, 3U);
        k_sleep(K_MSEC(1000));
    }
}
