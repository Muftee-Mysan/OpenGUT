#include <zephyr/kernel.h>

#include "test_audio.h"
#include "test_led.h"
#include "test_switches.h"

int main(void)
{
    if ((test_switches_init() < 0) || (test_led_set_all(TEST_LED_OFF) < 0)) {
        test_led_error_loop(4U);
    }

    while (1) {
        int ret;

        (void)test_led_show_only(1U);
        test_switch_wait_for_press(TEST_SWITCH_START_STOP);
        test_switch_wait_release(TEST_SWITCH_START_STOP);
        (void)test_led_show_only(3U);

        ret = test_audio_play_wav(TEST_AUDIO_WAV_PATH, 0U);
        if (ret == 0) {
            (void)test_led_blink(1U, 200U, 200U, 3U);
        } else {
            (void)test_led_blink(4U, 150U, 150U, 10U);
        }

        test_switches_clear_all();
    }
}
