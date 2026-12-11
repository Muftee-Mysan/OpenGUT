#include <zephyr/kernel.h>

#include "test_audio.h"
#include "test_led.h"
#include "test_power.h"
#include "test_sd.h"
#include "test_switches.h"

static void wait_next_stage(uint8_t stage_led)
{
    (void)test_led_show_only(stage_led);
    test_switch_wait_for_press(TEST_SWITCH_START_STOP);
    test_switch_wait_release(TEST_SWITCH_START_STOP);
    test_switches_clear_all();
}

int main(void)
{
    int ret;

    if ((test_switches_init() < 0) || (test_led_set_all(TEST_LED_OFF) < 0)) {
        test_led_error_loop(4U);
    }

    ret = test_power_configure_vdd_3v3();
    if (ret < 0) {
        test_led_error_loop(4U);
    }

    wait_next_stage(1U);
    ret = test_sd_write_sample();
    if (ret < 0) {
        test_led_error_loop(4U);
    }
    (void)test_led_blink(1U, 150U, 150U, 3U);

    wait_next_stage(2U);
    ret = test_audio_play_sine(3U);
    if (ret < 0) {
        test_led_error_loop(4U);
    }
    (void)test_led_blink(2U, 150U, 150U, 3U);

    wait_next_stage(3U);
    ret = test_audio_play_wav(TEST_AUDIO_WAV_PATH, 0U);
    if (ret < 0) {
        test_led_error_loop(4U);
    }
    (void)test_led_blink(3U, 150U, 150U, 3U);

    while (1) {
        (void)test_led_chase(120U, 2U);
        k_sleep(K_MSEC(1000));
    }
}
