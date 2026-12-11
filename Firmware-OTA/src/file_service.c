/*
 * SD card files for the app: list the recordings and send one over
 * Bluetooth (OP_LIST_FILES / OP_READ_FILE in ble_audio.h).
 *
 * Runs on its own thread so slow card access never blocks Bluetooth or the
 * microphones. A file can't be sent while a recording is running: reading
 * the card at the same time could make the recording miss audio.
 */

#include <errno.h>
#include <stdio.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/devicetree.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/logging/log.h>

#include "ble_audio.h"
#include "sd_recorder.h"

LOG_MODULE_REGISTER(file_service, LOG_LEVEL_INF);

#if defined(CONFIG_FAT_FILESYSTEM_ELM) && DT_NODE_EXISTS(DT_NODELABEL(ffs1))

#include <zephyr/fs/fs.h>

#define READ_BUF_BYTES  2048
#define MAX_PATH        80

static bool is_wav(const char *name)
{
    size_t n = strlen(name);

    return n > 4 && (strcmp(&name[n - 4], ".WAV") == 0 || strcmp(&name[n - 4], ".wav") == 0);
}

/* Sends one entry per WAV file in folder ("" = the card's top level). */
static int list_folder(const char *folder, uint16_t *count)
{
    struct fs_dir_t dir;
    struct fs_dirent ent;
    char path[MAX_PATH];
    uint8_t entry[4 + MAX_PATH];
    int err;

    if (folder[0]) {
        snprintf(path, sizeof(path), SD_MOUNT_POINT "/%s", folder);
    } else {
        snprintf(path, sizeof(path), SD_MOUNT_POINT);   /* top level */
    }
    fs_dir_t_init(&dir);
    err = fs_opendir(&dir, path);
    if (err) {
        return (err == -ENOENT) ? 0 : err;   /* no REC folder yet: fine */
    }

    while ((err = fs_readdir(&dir, &ent)) == 0 && ent.name[0] != '\0') {
        if (ent.type != FS_DIR_ENTRY_FILE || !is_wav(ent.name)) {
            continue;
        }

        int n = snprintf((char *)&entry[4], MAX_PATH, "%s%s%s",
                         folder, folder[0] ? "/" : "", ent.name);
        size_t len = 4 + MIN((size_t)n, MAX_PATH - 1);

        len = MIN(len, ble_audio_response_max());
        sys_put_le32((uint32_t)ent.size, entry);
        err = ble_audio_respond(OP_LIST_FILES, RESULT_MORE, entry, len);
        if (err) {
            break;
        }
        (*count)++;
    }
    fs_closedir(&dir);
    return err;
}

static void list_files(void)
{
    uint16_t count = 0;
    int err = sd_card_mount();

    if (err == 0) {
        err = list_folder(SD_REC_FOLDER, &count);
    }
    if (err == 0) {
        err = list_folder("", &count);      /* older recordings at the top */
    }

    uint8_t end[2];

    sys_put_le16(count, end);
    ble_audio_respond(OP_LIST_FILES, err, end, sizeof(end));
    LOG_INF("Listed %u recordings (%d)", count, err);
}

/* Paths come from the app: only plain names inside the card. */
static bool path_ok(const char *p, size_t len)
{
    return len > 0 && len < MAX_PATH && p[0] != '/' && strstr(p, "..") == NULL &&
           memchr(p, '\0', len) == NULL;
}

static void read_file(const uint8_t *arg, size_t arg_len)
{
    static uint8_t buf[READ_BUF_BYTES];
    char path[sizeof(SD_MOUNT_POINT) + MAX_PATH];
    struct fs_file_t file;
    uint32_t total = 0;
    int err;

    (void)ble_audio_take_cancel();          /* forget an old cancel */

    if (!path_ok((const char *)arg, arg_len)) {
        ble_audio_respond(OP_READ_FILE, -EINVAL, &total, sizeof(total));
        return;
    }
    if (sd_recorder_active()) {
        ble_audio_respond(OP_READ_FILE, -EBUSY, &total, sizeof(total));
        return;
    }
    err = sd_card_mount();
    if (err) {
        ble_audio_respond(OP_READ_FILE, err, &total, sizeof(total));
        return;
    }

    memcpy(path, SD_MOUNT_POINT "/", sizeof(SD_MOUNT_POINT));
    memcpy(&path[sizeof(SD_MOUNT_POINT)], arg, arg_len);
    path[sizeof(SD_MOUNT_POINT) + arg_len] = '\0';

    fs_file_t_init(&file);
    err = fs_open(&file, path, FS_O_READ);
    if (err) {
        ble_audio_respond(OP_READ_FILE, err, &total, sizeof(total));
        return;
    }

    LOG_INF("Sending %s", path);
    ble_audio_set_transfer(true);

    uint8_t pkt[4 + 240];

    while (err == 0) {
        ssize_t n = fs_read(&file, buf, sizeof(buf));

        if (n < 0) {
            err = (int)n;
            break;
        }
        if (n == 0) {
            break;                          /* end of file */
        }

        for (ssize_t off = 0; off < n && err == 0;) {
            if (ble_audio_take_cancel()) {
                err = -ECANCELED;
                break;
            }
            size_t max = MIN(ble_audio_response_max(), sizeof(pkt));

            if (max <= 4) {
                err = -ENOTCONN;            /* phone gone */
                break;
            }
            size_t chunk = MIN((size_t)(n - off), max - 4);

            sys_put_le32(total, pkt);
            memcpy(&pkt[4], &buf[off], chunk);
            err = ble_audio_respond(OP_READ_FILE, RESULT_MORE, pkt, 4 + chunk);
            off += chunk;
            total += chunk;
        }
    }

    fs_close(&file);
    ble_audio_set_transfer(false);
    ble_audio_respond(OP_READ_FILE, err, &total, sizeof(total));
    LOG_INF("Sent %u bytes (%d)", total, err);
}

static void file_thread(void *a, void *b, void *c)
{
    ARG_UNUSED(a);
    ARG_UNUSED(b);
    ARG_UNUSED(c);

    struct ble_cmd cmd;

    while (1) {
        if (ble_audio_get_file_command(&cmd, K_FOREVER) != 0) {
            continue;
        }
        switch (cmd.data[0]) {
        case OP_LIST_FILES:
            list_files();
            break;
        case OP_READ_FILE:
            read_file(&cmd.data[1], cmd.len - 1);
            break;
        default:
            break;
        }
    }
}

/* Lower priority than the microphones (main) and the live-audio sender. */
K_THREAD_DEFINE(file_tid, 4096, file_thread, NULL, NULL, NULL, 9, 0, 0);

#else /* no SD card on this board */

static void file_thread(void *a, void *b, void *c)
{
    ARG_UNUSED(a);
    ARG_UNUSED(b);
    ARG_UNUSED(c);

    struct ble_cmd cmd;
    uint8_t zero[4] = { 0 };

    while (1) {
        if (ble_audio_get_file_command(&cmd, K_FOREVER) == 0) {
            ble_audio_respond(cmd.data[0], -ENOTSUP, zero,
                              cmd.data[0] == OP_LIST_FILES ? 2 : 4);
        }
    }
}

K_THREAD_DEFINE(file_tid, 1024, file_thread, NULL, NULL, NULL, 9, 0, 0);

#endif
