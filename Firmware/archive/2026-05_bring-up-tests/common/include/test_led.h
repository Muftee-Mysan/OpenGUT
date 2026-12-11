#ifndef TEST_LED_H
#define TEST_LED_H

#include <stdint.h>

typedef enum {
    TEST_LED_OFF = 0,
    TEST_LED_ON = 1,
} test_led_state_t;

int test_led_set(uint8_t led_number, test_led_state_t state);
int test_led_set_all(test_led_state_t state);
int test_led_show_only(uint8_t led_number);
int test_led_blink(uint8_t led_number, uint32_t on_ms, uint32_t off_ms, uint32_t count);
int test_led_blink_all(uint32_t on_ms, uint32_t off_ms, uint32_t count);
int test_led_chase(uint32_t step_ms, uint32_t rounds);
void test_led_error_loop(uint8_t led_number);

#endif
