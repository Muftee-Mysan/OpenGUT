/* Wall clock set by the app (see dev_clock.h). */

#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "dev_clock.h"

LOG_MODULE_REGISTER(dev_clock, LOG_LEVEL_INF);

static bool clock_set;
static int64_t local_s_at_set;   /* local time (UTC + offset) when set */
static int64_t uptime_ms_at_set;

void dev_clock_set(int64_t unix_s, int16_t utc_offset_min)
{
    unsigned int key = irq_lock();

    local_s_at_set = unix_s + (int64_t)utc_offset_min * 60;
    uptime_ms_at_set = k_uptime_get();
    clock_set = true;
    irq_unlock(key);

    struct tm t;

    if (dev_clock_local(&t)) {
        LOG_INF("Clock set: %04d-%02d-%02d %02d:%02d:%02d (UTC%+d min)",
                t.tm_year + 1900, t.tm_mon + 1, t.tm_mday,
                t.tm_hour, t.tm_min, t.tm_sec, utc_offset_min);
    }
}

bool dev_clock_is_set(void)
{
    return clock_set;
}

bool dev_clock_local(struct tm *out)
{
    if (!clock_set) {
        return false;
    }

    unsigned int key = irq_lock();
    int64_t now_s = local_s_at_set + (k_uptime_get() - uptime_ms_at_set) / 1000;

    irq_unlock(key);

    time_t t = (time_t)now_s;

    /* Local time was folded in above, so UTC conversion gives local fields. */
    return gmtime_r(&t, out) != NULL;
}
