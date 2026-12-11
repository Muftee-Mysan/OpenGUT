#include <zephyr/kernel.h>

#include "test_led.h"
#include "test_switches.h"

#define LONG_PRESS_MS 700U

int main(void)
{
    uint8_t selected_led = 1U;

    if ((test_led_set_all(TEST_LED_OFF) < 0) || (test_switches_init() < 0)) {
        test_led_error_loop(4U);
    }

    (void)test_led_show_only(selected_led);
    test_switches_clear_all();

    while (1) {
        if (test_switch_pressed(TEST_SWITCH_MODE)) {
            uint8_t action = test_switch_read_action(TEST_SWITCH_MODE, LONG_PRESS_MS);

            if (action == TEST_SWITCH_LONG_PRESS) {
                selected_led = (selected_led == 1U) ? 4U : selected_led - 1U;
            } else {
                selected_led = (selected_led == 4U) ? 1U : selected_led + 1U;
            }

            (void)test_led_show_only(selected_led);
        }

        if (test_switch_pressed(TEST_SWITCH_START_STOP)) {
            uint8_t action = test_switch_read_action(TEST_SWITCH_START_STOP, LONG_PRESS_MS);

            if (action == TEST_SWITCH_LONG_PRESS) {
                (void)test_led_blink_all(150U, 150U, 4U);
            } else {
                (void)test_led_chase(120U, 3U);
            }

            (void)test_led_show_only(selected_led);
        }

        k_sleep(K_MSEC(20));
    }
}
