#include <zephyr/kernel.h>

#include "test_audio.h"
#include "test_led.h"
#include "test_switches.h"

int main(void)
{
    uint32_t pass = 0U;

    if ((test_switches_init() < 0) || (test_led_set_all(TEST_LED_OFF) < 0)) {
        test_led_error_loop(4U);
    }

    while (1) {
        int ret;

        (void)test_led_show_only(1U);
        test_switch_wait_for_press(TEST_SWITCH_START_STOP);
        test_switch_wait_release(TEST_SWITCH_START_STOP);

        (void)test_led_show_only(2U);
        ret = test_audio_play_sine(1U);
        if (ret < 0) {
            test_led_error_loop(4U);
        }

        pass++;
        (void)test_led_show_only((uint8_t)((pass % 4U) + 1U));
        k_sleep(K_MSEC(500));
        test_switches_clear_all();
    }
}
