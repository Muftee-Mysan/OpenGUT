#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

#include <app_version.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/spinlock.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/ring_buffer.h>

#include "imu.h"
#include "imu_log.h"

#if IMU_PRESENT
#define IMU_LOG_RING_SIZE 16384U   /* ~2 s of rows at 100 Hz: rides out slow card writes */
#else
#define IMU_LOG_RING_SIZE 64U      /* no IMU on this board: the log never opens */
#endif
#define IMU_LOG_WRITE_MIN 512U     /* batch small rows into larger card writes */
#define IMU_LOG_WRITE_CHUNK 4096U
#define IMU_LOG_SYNC_EVERY 20U     /* fs_sync every ~2 s of audio blocks */
#define IMU_LOG_PATH_MAX 96U
#define IMU_LOG_LINE_MAX 72U
#define IMU_LOG_SUFFIX "_imu.csv"

RING_BUF_DECLARE(log_ring, IMU_LOG_RING_SIZE);

static struct k_spinlock ring_lock;
static struct fs_file_t log_file;
static atomic_t log_open;
static atomic_t records_written;
static atomic_t records_dropped;
static bool wanted;
static uint32_t writes_since_sync;

static const char *const kind_names[] = {
    [IMU_KIND_ACCEL] = "a",
    [IMU_KIND_GYRO] = "g",
    [IMU_KIND_GRAVITY] = "gr",
    [IMU_KIND_LINEAR_ACCEL] = "la",
    [IMU_KIND_ANY_MOTION] = "am",
    [IMU_KIND_NO_MOTION] = "nm",
    [IMU_KIND_ACCURACY] = "acc",
};

void Imu_Log_Set_Wanted(bool value)
{
    wanted = value;
}

bool Imu_Log_Is_Open(void)
{
    return atomic_get(&log_open) != 0;
}

void Imu_Log_Stats(uint32_t *records, uint32_t *dropped)
{
    *records = (uint32_t)atomic_get(&records_written);
    *dropped = (uint32_t)atomic_get(&records_dropped);
}

/* Any thread: append one line, or count it as dropped if the buffer is full. */
static bool append(const char *line, size_t length)
{
    k_spinlock_key_t key = k_spin_lock(&ring_lock);
    bool ok = ring_buf_space_get(&log_ring) >= length;

    if (ok) {
        (void)ring_buf_put(&log_ring, (const uint8_t *)line, length);
    }
    k_spin_unlock(&ring_lock, key);

    return ok;
}

static void append_line(const char *line, int length, bool is_record)
{
    if ((length <= 0) || (length >= IMU_LOG_LINE_MAX) || !Imu_Log_Is_Open()) {
        return;
    }

    if (!append(line, (size_t)length)) {
        atomic_inc(&records_dropped);
    } else if (is_record) {
        atomic_inc(&records_written);
    }
}

void Imu_Log_Comment(const char *text)
{
    char line[256];
    int length = snprintf(line, sizeof(line), "# %s\n", text);

    if ((length > 0) && ((size_t)length < sizeof(line)) && Imu_Log_Is_Open()) {
        (void)append(line, (size_t)length);
    }
}

void Imu_Log_Record(uint8_t kind, uint32_t ticks, int16_t x, int16_t y, int16_t z)
{
    char line[IMU_LOG_LINE_MAX];
    int length;

    if ((kind >= ARRAY_SIZE(kind_names)) || !Imu_Log_Is_Open()) {
        return;
    }

    length = snprintf(line, sizeof(line), "%" PRIu32 ",%s,%d,%d,%d\n",
                      ticks, kind_names[kind], x, y, z);
    append_line(line, length, true);
}

void Imu_Log_Imu_Sync(uint64_t bhi_ticks, int64_t uptime_ticks)
{
    char line[IMU_LOG_LINE_MAX];
    int length = snprintf(line, sizeof(line), "%" PRIu64 ",sync,%" PRId64 ",0,0\n",
                          bhi_ticks, uptime_ticks);

    append_line(line, length, false);
}

void Imu_Log_Audio_Sync(uint32_t frames_end, int64_t uptime_ticks)
{
    char line[IMU_LOG_LINE_MAX];
    int length = snprintf(line, sizeof(line), ",audio,%" PRIu32 ",%" PRId64 ",\n",
                          frames_end, uptime_ticks);

    append_line(line, length, false);
}

static int write_text(const char *text)
{
    size_t length = strlen(text);
    ssize_t written = fs_write(&log_file, text, length);

    if (written < 0) {
        return (int)written;
    }

    return ((size_t)written == length) ? 0 : -ENOSPC;
}

int Imu_Log_Open(const char *wav_path, uint32_t audio_rate, uint16_t channels)
{
    char path[IMU_LOG_PATH_MAX];
    char header[256];
    const char *slash = strrchr(wav_path, '/');
    size_t base_length = strlen(wav_path);
    k_spinlock_key_t key;
    int ret;

    if (!wanted) {
        return 0;
    }

    if ((base_length > 4U) && (strcasecmp(&wav_path[base_length - 4U], ".wav") == 0)) {
        base_length -= 4U;
    }
    if ((base_length + sizeof(IMU_LOG_SUFFIX)) > sizeof(path)) {
        return -ENAMETOOLONG;
    }
    memcpy(path, wav_path, base_length);
    memcpy(&path[base_length], IMU_LOG_SUFFIX, sizeof(IMU_LOG_SUFFIX));

    fs_file_t_init(&log_file);
    ret = fs_open(&log_file, path, FS_O_CREATE | FS_O_WRITE | FS_O_TRUNC);
    if (ret < 0) {
        return ret;
    }

    (void)snprintf(header, sizeof(header),
                   "# OpenGUT IMU log v1, firmware %s\n"
                   "# wav %s, audio_rate_hz %" PRIu32 ", channels %u\n"
                   "# clocks: ticks = BHI360 time (1/64000 s); uptime = nRF uptime (1/%u s); "
                   "frames = audio frames recorded when a block arrived\n"
                   "ticks,sensor,x,y,z\n",
                   APP_VERSION_STRING, (slash != NULL) ? (slash + 1) : wav_path, audio_rate,
                   channels, (unsigned int)CONFIG_SYS_CLOCK_TICKS_PER_SEC);
    ret = write_text(header);
    if (ret < 0) {
        (void)fs_close(&log_file);
        return ret;
    }

    key = k_spin_lock(&ring_lock);
    ring_buf_reset(&log_ring);
    k_spin_unlock(&ring_lock, key);

    atomic_set(&records_written, 0);
    atomic_set(&records_dropped, 0);
    writes_since_sync = 0U;
    atomic_set(&log_open, 1);
    return 0;
}

static int flush_ring(size_t minimum)
{
    for (;;) {
        uint8_t *data;
        uint32_t size;
        ssize_t written;
        k_spinlock_key_t key = k_spin_lock(&ring_lock);

        if (ring_buf_size_get(&log_ring) < MAX(minimum, 1U)) {
            k_spin_unlock(&ring_lock, key);
            return 0;
        }
        size = ring_buf_get_claim(&log_ring, &data, IMU_LOG_WRITE_CHUNK);
        k_spin_unlock(&ring_lock, key);

        written = fs_write(&log_file, data, size);

        key = k_spin_lock(&ring_lock);
        (void)ring_buf_get_finish(&log_ring, size);
        k_spin_unlock(&ring_lock, key);

        if ((written < 0) || ((uint32_t)written != size)) {
            return (written < 0) ? (int)written : -ENOSPC;
        }
    }
}

int Imu_Log_Service(void)
{
    int ret;

    if (!Imu_Log_Is_Open()) {
        return 0;
    }

    ret = flush_ring(IMU_LOG_WRITE_MIN);
    if ((ret == 0) && (++writes_since_sync >= IMU_LOG_SYNC_EVERY)) {
        writes_since_sync = 0U;
        ret = fs_sync(&log_file);
    }

    if (ret < 0) {
        /* Card trouble: give up on the IMU file, keep the audio recording going. */
        atomic_set(&log_open, 0);
        (void)fs_close(&log_file);
    }

    return ret;
}

int Imu_Log_Close(void)
{
    int ret;
    int close_ret;

    if (!Imu_Log_Is_Open()) {
        return 0;
    }

    atomic_set(&log_open, 0);
    ret = flush_ring(1U);
    close_ret = fs_close(&log_file);

    return (ret < 0) ? ret : close_ret;
}
