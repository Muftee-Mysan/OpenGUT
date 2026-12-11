#include <errno.h>
#include <stdbool.h>
#include <stddef.h>

#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>

#include "test_switches.h"

#define SWITCH_DEBOUNCE_MS 20U
#define SWITCH_POLL_MS 20U

static const struct gpio_dt_spec switches[] = {
    GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios),
    GPIO_DT_SPEC_GET(DT_ALIAS(sw1), gpios),
};

static bool initialized;
static struct gpio_callback callbacks[ARRAY_SIZE(switches)];
static atomic_t events;
static uint32_t last_press_ms[ARRAY_SIZE(switches)];

static int switch_index(uint8_t switch_number, size_t *index)
{
    if ((switch_number == 0U) || (switch_number > ARRAY_SIZE(switches))) {
        return -EINVAL;
    }

    *index = switch_number - 1U;
    return 0;
}

static void switch_isr(const struct device *port,
                       struct gpio_callback *callback,
                       gpio_port_pins_t pins)
{
    uint32_t now = k_uptime_get_32();

    for (size_t i = 0; i < ARRAY_SIZE(switches); ++i) {
        if ((switches[i].port == port) &&
            ((pins & BIT(switches[i].pin)) != 0U) &&
            (callback == &callbacks[i])) {
            if ((now - last_press_ms[i]) >= SWITCH_DEBOUNCE_MS) {
                last_press_ms[i] = now;
                atomic_or(&events, BIT(i));
            }
            return;
        }
    }
}

int test_switches_init(void)
{
    if (initialized) {
        return 0;
    }

    for (size_t i = 0; i < ARRAY_SIZE(switches); ++i) {
        int ret;

        if (!gpio_is_ready_dt(&switches[i])) {
            return -ENODEV;
        }

        ret = gpio_pin_configure_dt(&switches[i], GPIO_INPUT);
        if (ret < 0) {
            return ret;
        }

        ret = gpio_pin_interrupt_configure_dt(&switches[i], GPIO_INT_EDGE_TO_ACTIVE);
        if (ret < 0) {
            return ret;
        }

        gpio_init_callback(&callbacks[i], switch_isr, BIT(switches[i].pin));

        ret = gpio_add_callback(switches[i].port, &callbacks[i]);
        if (ret < 0) {
            return ret;
        }
    }

    initialized = true;
    return 0;
}

bool test_switch_pressed(uint8_t switch_number)
{
    size_t index;
    atomic_val_t value;

    if ((test_switches_init() < 0) || (switch_index(switch_number, &index) < 0)) {
        return false;
    }

    value = atomic_and(&events, ~BIT(index));
    return (value & BIT(index)) != 0;
}

bool test_switch_is_down(uint8_t switch_number)
{
    size_t index;
    int value;

    if ((test_switches_init() < 0) || (switch_index(switch_number, &index) < 0)) {
        return false;
    }

    value = gpio_pin_get_dt(&switches[index]);
    return value > 0;
}

void test_switches_clear_all(void)
{
    (void)atomic_set(&events, 0);
}

void test_switch_wait_release(uint8_t switch_number)
{
    while (test_switch_is_down(switch_number)) {
        k_sleep(K_MSEC(SWITCH_POLL_MS));
    }
}

uint8_t test_switch_read_action(uint8_t switch_number, uint32_t long_press_ms)
{
    uint32_t pressed_ms = 0U;

    while (test_switch_is_down(switch_number)) {
        k_sleep(K_MSEC(SWITCH_POLL_MS));
        pressed_ms += SWITCH_POLL_MS;
    }

    return pressed_ms >= long_press_ms ? TEST_SWITCH_LONG_PRESS : TEST_SWITCH_SHORT_PRESS;
}

void test_switch_wait_for_press(uint8_t switch_number)
{
    test_switches_clear_all();

    while (!test_switch_pressed(switch_number)) {
        k_sleep(K_MSEC(SWITCH_POLL_MS));
    }
}
