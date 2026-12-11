/*
 * WAV recording to the SD card (see sd_recorder.h).
 *
 * The card is the "SD" disk mounted at /SD: by the fstab node in the board
 * overlay (ffs1, automount). If the card wasn't there at boot, it is
 * mounted when a recording starts. Needs in boards/nrf52840dk_nrf52840.conf:
 *   CONFIG_SPI=y, CONFIG_DISK_ACCESS=y, CONFIG_DISK_DRIVER_SDMMC=y,
 *   CONFIG_FILE_SYSTEM=y, CONFIG_FAT_FILESYSTEM_ELM=y
 */

#include <errno.h>
#include <stdio.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/devicetree.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/logging/log.h>

#include "dev_clock.h"
#include "sd_recorder.h"

LOG_MODULE_REGISTER(sd_recorder, LOG_LEVEL_INF);

#if defined(CONFIG_FAT_FILESYSTEM_ELM) && DT_NODE_EXISTS(DT_NODELABEL(ffs1))

#include <zephyr/fs/fs.h>

#define MOUNT_POINT        SD_MOUNT_POINT
#define WAV_HEADER_BYTES   44
#define MAX_FILE_NUMBER    9999

/* Rewrite the header (and flush to the card) every this many blocks:
 * 80 x 60 ms = 4.8 s, so a power cut loses at most ~5 s. */
#define SYNC_EVERY_BLOCKS  80

FS_FSTAB_DECLARE_ENTRY(DT_NODELABEL(ffs1));

static struct fs_file_t file;
static bool active;
static uint32_t data_bytes;
static uint32_t blocks_since_sync;
static uint32_t next_number = 1;

bool sd_recorder_active(void)
{
    return active;
}

static void fill_header(uint8_t h[WAV_HEADER_BYTES], uint32_t data_len)
{
    const uint32_t byte_rate = AUDIO_SAMPLE_RATE_HZ * AUDIO_CHANNELS * 2U;

    memcpy(&h[0], "RIFF", 4);
    sys_put_le32(36U + data_len, &h[4]);
    memcpy(&h[8], "WAVE", 4);
    memcpy(&h[12], "fmt ", 4);
    sys_put_le32(16U, &h[16]);                      /* fmt chunk size */
    sys_put_le16(1U, &h[20]);                       /* PCM */
    sys_put_le16(AUDIO_CHANNELS, &h[22]);
    sys_put_le32(AUDIO_SAMPLE_RATE_HZ, &h[24]);
    sys_put_le32(byte_rate, &h[28]);
    sys_put_le16(AUDIO_CHANNELS * 2U, &h[32]);      /* block align */
    sys_put_le16(16U, &h[34]);                      /* bits per sample */
    memcpy(&h[36], "data", 4);
    sys_put_le32(data_len, &h[40]);
}

/* Rewrites the header with the current length, then returns to the end. */
static int update_header(void)
{
    uint8_t h[WAV_HEADER_BYTES];
    int err;

    fill_header(h, data_bytes);

    err = fs_seek(&file, 0, FS_SEEK_SET);
    if (err == 0) {
        ssize_t n = fs_write(&file, h, sizeof(h));

        err = (n == (ssize_t)sizeof(h)) ? 0 : (n < 0 ? (int)n : -EIO);
    }
    int err2 = fs_seek(&file, 0, FS_SEEK_END);

    return err ? err : err2;
}

int sd_card_mount(void)
{
    struct fs_statvfs st;

    if (fs_statvfs(MOUNT_POINT, &st) == 0) {
        return 0;
    }

    /* No card at boot (or it was swapped): try to mount it now. */
    int err = fs_mount(&FS_FSTAB_ENTRY(DT_NODELABEL(ffs1)));

    if (err && err != -EBUSY) {
        LOG_ERR("SD card not available (mount %d)", err);
        return -ENODEV;
    }
    return 0;
}

int sd_recorder_start(char *name_out, size_t name_len)
{
    char path[64];
    struct fs_dirent ent;
    int err;

    if (active) {
        return -EALREADY;
    }

    err = sd_card_mount();
    if (err) {
        return err;
    }

    /* All recordings go into the REC folder. */
    err = fs_mkdir(MOUNT_POINT "/" SD_REC_FOLDER);
    if (err && err != -EEXIST) {
        LOG_ERR("Could not create the %s folder: %d", SD_REC_FOLDER, err);
        return err;
    }

    struct tm t;

    if (dev_clock_local(&t)) {
        /* Date and time; add _2, _3 ... if a file of that second exists. */
        for (int n = 1;; n++) {
            if (n == 1) {
                snprintf(path, sizeof(path),
                         MOUNT_POINT "/" SD_REC_FOLDER "/%04d%02d%02d_%02d%02d%02d.WAV",
                         t.tm_year + 1900, t.tm_mon + 1, t.tm_mday,
                         t.tm_hour, t.tm_min, t.tm_sec);
            } else {
                snprintf(path, sizeof(path),
                         MOUNT_POINT "/" SD_REC_FOLDER "/%04d%02d%02d_%02d%02d%02d_%d.WAV",
                         t.tm_year + 1900, t.tm_mon + 1, t.tm_mday,
                         t.tm_hour, t.tm_min, t.tm_sec, n);
            }
            if (fs_stat(path, &ent) == -ENOENT) {
                break;
            }
            if (n >= 99) {
                return -EEXIST;
            }
        }
    } else {
        /* No clock: next free REC_NNNN.WAV. */
        for (;; next_number++) {
            if (next_number > MAX_FILE_NUMBER) {
                return -ENOSPC;
            }
            snprintf(path, sizeof(path), MOUNT_POINT "/" SD_REC_FOLDER "/REC_%04u.WAV",
                     (unsigned int)next_number);
            if (fs_stat(path, &ent) == -ENOENT) {
                break;
            }
        }
        next_number++;
    }

    fs_file_t_init(&file);
    err = fs_open(&file, path, FS_O_CREATE | FS_O_RDWR);
    if (err) {
        LOG_ERR("Could not create %s: %d", path, err);
        return err;
    }

    data_bytes = 0;
    blocks_since_sync = 0;

    uint8_t h[WAV_HEADER_BYTES];

    fill_header(h, 0);
    ssize_t n = fs_write(&file, h, sizeof(h));

    if (n != (ssize_t)sizeof(h)) {
        fs_close(&file);
        return n < 0 ? (int)n : -EIO;
    }

    active = true;

    const char *name = path + sizeof(MOUNT_POINT);   /* skip "/SD:/" */

    if (name_out && name_len) {
        strncpy(name_out, name, name_len - 1);
        name_out[name_len - 1] = '\0';
    }
    LOG_INF("Recording to %s", path);
    return 0;
}

int sd_recorder_write(const struct audio_block *blk)
{
    if (!active) {
        return -EBADF;
    }

    ssize_t n = fs_write(&file, blk->s, sizeof(blk->s));

    if (n != (ssize_t)sizeof(blk->s)) {
        LOG_ERR("SD write failed: %d", (int)n);
        return n < 0 ? (int)n : -ENOSPC;    /* short write: card full */
    }
    data_bytes += (uint32_t)n;

    if (++blocks_since_sync >= SYNC_EVERY_BLOCKS) {
        blocks_since_sync = 0;
        int err = update_header();

        if (err == 0) {
            err = fs_sync(&file);
        }
        if (err) {
            LOG_ERR("SD sync failed: %d", err);
            return err;
        }
    }
    return 0;
}

int sd_recorder_stop(uint32_t *bytes_out)
{
    if (!active) {
        return 0;
    }
    active = false;

    int err = update_header();
    int err2 = fs_close(&file);

    if (bytes_out) {
        *bytes_out = WAV_HEADER_BYTES + data_bytes;
    }

    LOG_INF("Recording saved: %u s",
            (unsigned int)(data_bytes / (AUDIO_SAMPLE_RATE_HZ * AUDIO_CHANNELS * 2U)));
    return err ? err : err2;
}

#else /* no SD card on this board */

bool sd_recorder_active(void)
{
    return false;
}

int sd_recorder_start(char *name_out, size_t name_len)
{
    ARG_UNUSED(name_out);
    ARG_UNUSED(name_len);
    LOG_WRN("This board has no SD card");
    return -ENOTSUP;
}

int sd_recorder_write(const struct audio_block *blk)
{
    ARG_UNUSED(blk);
    return -ENOTSUP;
}

int sd_recorder_stop(uint32_t *bytes_out)
{
    if (bytes_out) {
        *bytes_out = 0;
    }
    return 0;
}

int sd_card_mount(void)
{
    return -ENOTSUP;
}

#endif
