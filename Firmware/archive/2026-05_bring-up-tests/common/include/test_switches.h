#ifndef TEST_SWITCHES_H
#define TEST_SWITCHES_H

#include <stdbool.h>
#include <stdint.h>

#define TEST_SWITCH_MODE 1U
#define TEST_SWITCH_START_STOP 2U

#define TEST_SWITCH_SHORT_PRESS 1U
#define TEST_SWITCH_LONG_PRESS 2U

int test_switches_init(void);
bool test_switch_pressed(uint8_t switch_number);
bool test_switch_is_down(uint8_t switch_number);
void test_switches_clear_all(void);
void test_switch_wait_release(uint8_t switch_number);
uint8_t test_switch_read_action(uint8_t switch_number, uint32_t long_press_ms);
void test_switch_wait_for_press(uint8_t switch_number);

#endif
