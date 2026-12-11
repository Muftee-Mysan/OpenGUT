#include <zephyr/kernel.h>

#include "test_led.h"
#include "test_sd.h"

int main(void)
{
    int ret = test_sd_verify_sample();

    if (ret == 0) {
        (void)test_led_blink(1U, 150U, 150U, 8U);
        (void)test_led_show_only(1U);
    } else {
        test_led_error_loop(4U);
    }

    while (1) {
        k_sleep(K_FOREVER);
    }
}
