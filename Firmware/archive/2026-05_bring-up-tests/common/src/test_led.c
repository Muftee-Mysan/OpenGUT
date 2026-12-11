#include <errno.h>
#include <stdbool.h>
#include <stddef.h>

#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>

#include "test_led.h"

static const struct gpio_dt_spec leds[] = {
    GPIO_DT_SPEC_GET(DT_ALIAS(led0), gpios),
    GPIO_DT_SPEC_GET(DT_ALIAS(led1), gpios),
    GPIO_DT_SPEC_GET(DT_ALIAS(led2), gpios),
    GPIO_DT_SPEC_GET(DT_ALIAS(led3), gpios),
};

static bool leds_initialized;

static int led_index(uint8_t led_number, size_t *index)
{
    if ((led_number == 0U) || (led_number > ARRAY_SIZE(leds))) {
        return -EINVAL;
    }

    *index = led_number - 1U;
    return 0;
}

static int led_init(void)
{
    if (leds_initialized) {
        return 0;
    }

    for (size_t i = 0; i < ARRAY_SIZE(leds); ++i) {
        int ret;

        if (!gpio_is_ready_dt(&leds[i])) {
            return -ENODEV;
        }

        ret = gpio_pin_configure_dt(&leds[i], GPIO_OUTPUT_INACTIVE);
        if (ret < 0) {
            return ret;
        }
    }

    leds_initialized = true;
    return 0;
}

int test_led_set(uint8_t led_number, test_led_state_t state)
{
    size_t index;
    int ret = led_init();

    if (ret < 0) {
        return ret;
    }

    ret = led_index(led_number, &index);
    if (ret < 0) {
        return ret;
    }

    return gpio_pin_set_dt(&leds[index], state == TEST_LED_ON);
}

int test_led_set_all(test_led_state_t state)
{
    for (uint8_t led = 1U; led <= ARRAY_SIZE(leds); ++led) {
        int ret = test_led_set(led, state);

        if (ret < 0) {
            return ret;
        }
    }

    return 0;
}

int test_led_show_only(uint8_t led_number)
{
    for (uint8_t led = 1U; led <= ARRAY_SIZE(leds); ++led) {
        int ret = test_led_set(led, led == led_number ? TEST_LED_ON : TEST_LED_OFF);

        if (ret < 0) {
            return ret;
        }
    }

    return 0;
}

int test_led_blink(uint8_t led_number, uint32_t on_ms, uint32_t off_ms, uint32_t count)
{
    for (uint32_t i = 0U; i < count; ++i) {
        int ret = test_led_set(led_number, TEST_LED_ON);

        if (ret < 0) {
            return ret;
        }

        k_sleep(K_MSEC(on_ms));

        ret = test_led_set(led_number, TEST_LED_OFF);
        if (ret < 0) {
            return ret;
        }

        k_sleep(K_MSEC(off_ms));
    }

    return 0;
}

int test_led_blink_all(uint32_t on_ms, uint32_t off_ms, uint32_t count)
{
    for (uint32_t i = 0U; i < count; ++i) {
        int ret = test_led_set_all(TEST_LED_ON);

        if (ret < 0) {
            return ret;
        }

        k_sleep(K_MSEC(on_ms));

        ret = test_led_set_all(TEST_LED_OFF);
        if (ret < 0) {
            return ret;
        }

        k_sleep(K_MSEC(off_ms));
    }

    return 0;
}

int test_led_chase(uint32_t step_ms, uint32_t rounds)
{
    for (uint32_t round = 0U; round < rounds; ++round) {
        for (uint8_t led = 1U; led <= ARRAY_SIZE(leds); ++led) {
            int ret = test_led_show_only(led);

            if (ret < 0) {
                return ret;
            }

            k_sleep(K_MSEC(step_ms));
        }
    }

    return test_led_set_all(TEST_LED_OFF);
}

void test_led_error_loop(uint8_t led_number)
{
    while (1) {
        (void)test_led_blink(led_number, 150U, 250U, 1U);
    }
}
