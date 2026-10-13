#include <errno.h>
#include <string.h>
#include <time.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/util.h>

#include "app_config.h"
#include "remote.h"

#define REMOTE_QUEUE_DEPTH 4

K_MSGQ_DEFINE(remote_queue, sizeof(remote_cmd_t), REMOTE_QUEUE_DEPTH, 4);
K_MUTEX_DEFINE(remote_file_lock);

static atomic_t stop_pending;
static volatile uint8_t current_mode;
static volatile bool mode_running;
static volatile int64_t mode_started_at;
static volatile int8_t last_result;
static char playback_file[APP_CONFIG_NAME_MAX_LEN];
static volatile bool clock_set;
static volatile int64_t clock_offset_s; /* local time = uptime + offset */

int Remote_Post(remote_action_t action, uint8_t mode)
{
    remote_cmd_t cmd = {
        .action = action,
        .mode = mode,
    };

    /* Stop must reach a running mode immediately, not wait in the queue. */
    if (action == REMOTE_STOP_MODE) {
        atomic_set(&stop_pending, 1);
        return 0;
    }

    return k_msgq_put(&remote_queue, &cmd, K_NO_WAIT);
}

bool Remote_Get(remote_cmd_t *cmd)
{
    return k_msgq_get(&remote_queue, cmd, K_NO_WAIT) == 0;
}

void Remote_Flush(void)
{
    k_msgq_purge(&remote_queue);
    atomic_set(&stop_pending, 0);
}

bool Remote_Take_Stop(void)
{
    return atomic_set(&stop_pending, 0) != 0;
}

void Remote_Set_Mode(uint8_t mode, bool running)
{
    if (running && !mode_running) {
        mode_started_at = k_uptime_get();
    }

    current_mode = mode;
    mode_running = running;
}

void Remote_Set_Last_Result(int result)
{
    last_result = (int8_t)CLAMP(result, INT8_MIN, INT8_MAX);
}

uint8_t Remote_Mode(void)
{
    return current_mode;
}

bool Remote_Is_Running(void)
{
    return mode_running;
}

uint32_t Remote_Elapsed_Ms(void)
{
    return mode_running ? (uint32_t)(k_uptime_get() - mode_started_at) : 0U;
}

int8_t Remote_Last_Result(void)
{
    return last_result;
}

void Remote_Set_Playback_File(const char *name)
{
    (void)k_mutex_lock(&remote_file_lock, K_FOREVER);
    (void)strncpy(playback_file, name, sizeof(playback_file) - 1U);
    playback_file[sizeof(playback_file) - 1U] = '\0';
    k_mutex_unlock(&remote_file_lock);
}

void Remote_Get_Playback_File(char *buffer, size_t buffer_size)
{
    if (buffer_size == 0U) {
        return;
    }

    (void)k_mutex_lock(&remote_file_lock, K_FOREVER);
    (void)strncpy(buffer, playback_file, buffer_size - 1U);
    buffer[buffer_size - 1U] = '\0';
    k_mutex_unlock(&remote_file_lock);
}

void Remote_Set_Clock(int64_t unix_seconds, int16_t utc_offset_minutes)
{
    clock_offset_s = unix_seconds + ((int64_t)utc_offset_minutes * 60) - (k_uptime_get() / 1000);
    clock_set = true;
}

/* Days since 1970-01-01 to a civil date (H. Hinnant's algorithm, proleptic Gregorian). */
static void civil_from_days(int64_t days, int *year, int *month, int *day)
{
    int64_t z = days + 719468;
    int64_t era = ((z >= 0) ? z : (z - 146096)) / 146097;
    int64_t doe = z - (era * 146097);
    int64_t yoe = (doe - (doe / 1460) + (doe / 36524) - (doe / 146096)) / 365;
    int64_t doy = doe - ((365 * yoe) + (yoe / 4) - (yoe / 100));
    int64_t mp = ((5 * doy) + 2) / 153;

    *day = (int)(doy - (((153 * mp) + 2) / 5) + 1);
    *month = (int)((mp < 10) ? (mp + 3) : (mp - 9));
    *year = (int)((yoe + (era * 400)) + ((*month <= 2) ? 1 : 0));
}

bool Remote_Get_Local_Time(struct tm *local_time)
{
    int64_t now;
    int64_t days;
    int64_t seconds;
    int year;
    int month;
    int day;

    if (!clock_set || (local_time == NULL)) {
        return false;
    }

    now = clock_offset_s + (k_uptime_get() / 1000);
    days = now / 86400;
    seconds = now % 86400;
    if (seconds < 0) {
        seconds += 86400;
        days -= 1;
    }

    civil_from_days(days, &year, &month, &day);

    memset(local_time, 0, sizeof(*local_time));
    local_time->tm_year = year - 1900;
    local_time->tm_mon = month - 1;
    local_time->tm_mday = day;
    local_time->tm_hour = (int)(seconds / 3600);
    local_time->tm_min = (int)((seconds % 3600) / 60);
    local_time->tm_sec = (int)(seconds % 60);
    return true;
}
