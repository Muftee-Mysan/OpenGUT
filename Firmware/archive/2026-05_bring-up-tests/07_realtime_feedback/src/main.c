#include <stdbool.h>

#include <zephyr/kernel.h>

#include "test_audio.h"
#include "test_led.h"
#include "test_switches.h"

struct monitor_status {
    uint32_t last_toggle_ms;
    bool led_on;
};

static bool stop_monitor(void *context)
{
    struct monitor_status *status = context;
    uint32_t now = k_uptime_get_32();

    if ((now - status->last_toggle_ms) >= 300U) {
        status->last_toggle_ms = now;
        status->led_on = !status->led_on;
        (void)test_led_set(2U, status->led_on ? TEST_LED_ON : TEST_LED_OFF);
    }

    return test_switch_pressed(TEST_SWITCH_START_STOP);
}

int main(void)
{
    if ((test_switches_init() < 0) || (test_led_set_all(TEST_LED_OFF) < 0)) {
        test_led_error_loop(4U);
    }

    while (1) {
        struct monitor_status status = {0};
        int ret;

        (void)test_led_show_only(1U);
        test_switch_wait_for_press(TEST_SWITCH_START_STOP);
        test_switch_wait_release(TEST_SWITCH_START_STOP);
        test_switches_clear_all();

        ret = test_audio_live_monitor_until(stop_monitor, &status);
        if (ret == 0) {
            (void)test_led_blink(1U, 200U, 200U, 5U);
        } else {
            (void)test_led_blink(4U, 150U, 150U, 10U);
        }
    }
}
