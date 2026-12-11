#ifndef DEV_CLOCK_H
#define DEV_CLOCK_H

#include <stdbool.h>
#include <stdint.h>
#include <time.h>

/*
 * Wall clock for naming recordings. The board has no battery-backed
 * clock: the app sets the date and time (OP_SET_TIME) each time it
 * connects, and the clock then runs from the system uptime until the
 * board is switched off.
 */

/* unix_s: seconds since 1970 (UTC); utc_offset_min: the phone's time zone. */
void dev_clock_set(int64_t unix_s, int16_t utc_offset_min);

bool dev_clock_is_set(void);

/* Current local time. Returns false (and leaves *out alone) if not set. */
bool dev_clock_local(struct tm *out);

#endif /* DEV_CLOCK_H */
