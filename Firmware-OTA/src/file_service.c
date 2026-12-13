/*
 * SD card files for the app: list the recordings, send one over Bluetooth,
 * and run the bowel-sound classifier on one (OP_LIST_FILES / OP_READ_FILE /
 * OP_ANALYZE_FILE in ble_audio.h).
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

#include "audio_capture.h"
#include "ble_audio.h"
#include "bs_classify.h"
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

/* ---- Bowel-sound analysis of a recording ------------------------------------ */

#define PROGRESS_EVERY_MS  500

static struct {
    uint32_t seq;
    uint32_t samples;
    uint16_t kept[BS_TYPE_COUNT];
    int err;                            /* first failed send */
} an;

static void on_file_event(const struct bs_event *ev, void *user)
{
    ARG_UNUSED(user);
    uint8_t m[1 + BS_MSG_LEN];

    if (ev->reject == BS_KEPT && ev->type < BS_TYPE_COUNT) {
        an.kept[ev->type]++;
    }
    m[0] = 1;                           /* kind: event */
    bs_pack_event(&m[1], ev, 0, ++an.seq,
                  (uint32_t)((uint64_t)an.samples * 1000U / BS_SAMPLE_RATE), an.kept);
    int err = ble_audio_respond(OP_ANALYZE_FILE, RESULT_MORE, m, sizeof(m));

    if (err && !an.err) {
        an.err = err;
    }
}

/* Finds the format and the audio data of a WAV file. Returns the offset
 * of the samples, or a negative errno. */
static int wav_open(struct fs_file_t *f, int *channels)
{
    uint8_t h[12], ch[8], fmt[16];
    bool have_fmt = false;
    int rate = 0, bits = 0;

    if (fs_read(f, h, 12) != 12 || memcmp(h, "RIFF", 4) || memcmp(&h[8], "WAVE", 4)) {
        return -EINVAL;
    }
    while (fs_read(f, ch, 8) == 8) {
        uint32_t len = sys_get_le32(&ch[4]);
        off_t here = fs_tell(f);

        if (!memcmp(ch, "fmt ", 4)) {
            if (len < 16 || fs_read(f, fmt, 16) != 16) {
                return -EINVAL;
            }
            *channels = sys_get_le16(&fmt[2]);
            rate = (int)sys_get_le32(&fmt[4]);
            bits = sys_get_le16(&fmt[14]);
            have_fmt = true;
        } else if (!memcmp(ch, "data", 4)) {
            if (!have_fmt || rate != BS_SAMPLE_RATE || bits != 16 ||
                *channels < 1 || *channels > 2) {
                return -ENOTSUP;        /* not a 16 kHz 16-bit recording */
            }
            return (int)here;
        }
        if (fs_seek(f, here + (off_t)len + (off_t)(len & 1), FS_SEEK_SET)) {
            break;
        }
    }
    return -EINVAL;
}

static void analyze_file(const uint8_t *arg, size_t arg_len)
{
    static int16_t lr[2 * AUDIO_BLOCK_FRAMES];      /* [ambient, body] */
    char path[sizeof(SD_MOUNT_POINT) + MAX_PATH];
    uint8_t end[4 + 4 + 2 * BS_TYPE_COUNT] = { 0 };
    struct fs_file_t file;
    struct fs_dirent st;
    int channels = 2;
    int err;

    (void)ble_audio_take_cancel();
    memset(&an, 0, sizeof(an));

    if (!path_ok((const char *)arg, arg_len)) {
        ble_audio_respond(OP_ANALYZE_FILE, -EINVAL, end, sizeof(end));
        return;
    }
    /* one classifier: not while the mics use it */
    if (!bs_claim(BS_OWNER_FILE)) {
        ble_audio_respond(OP_ANALYZE_FILE, -EBUSY, end, sizeof(end));
        return;
    }
    err = sd_card_mount();
    memcpy(path, SD_MOUNT_POINT "/", sizeof(SD_MOUNT_POINT));
    memcpy(&path[sizeof(SD_MOUNT_POINT)], arg, arg_len);
    path[sizeof(SD_MOUNT_POINT) + arg_len] = '\0';

    fs_file_t_init(&file);
    if (err == 0) {
        err = fs_stat(path, &st);
    }
    if (err == 0) {
        err = fs_open(&file, path, FS_O_READ);
    }
    if (err) {
        bs_release(BS_OWNER_FILE);
        ble_audio_respond(OP_ANALYZE_FILE, err, end, sizeof(end));
        return;
    }

    int data_at = wav_open(&file, &channels);

    if (data_at < 0) {
        fs_close(&file);
        bs_release(BS_OWNER_FILE);
        ble_audio_respond(OP_ANALYZE_FILE, data_at, end, sizeof(end));
        return;
    }

    /* the whole rest of the file: a recording cut short by a reset may
     * have an out-of-date header */
    uint32_t frame_bytes = 2U * (uint32_t)channels;
    uint32_t total_frames = (uint32_t)((st.size - (size_t)data_at) / frame_bytes);
    uint32_t total_ms = (uint32_t)((uint64_t)total_frames * 1000U / BS_SAMPLE_RATE);
    struct bs_params p;

    bs_default_params(&p);
    p.use_ambient = channels == 2;
    bs_reset(&p, on_file_event, NULL);
    ble_audio_set_transfer(true);
    LOG_INF("Analysing %s (%u s)", path, total_ms / 1000);

    int64_t last_progress = 0;
    int64_t t0 = k_uptime_get();

    while (err == 0 && an.err == 0) {
        if (ble_audio_take_cancel()) {
            err = -ECANCELED;
            break;
        }
        ssize_t n = fs_read(&file, lr, frame_bytes * AUDIO_BLOCK_FRAMES);

        if (n < 0) {
            err = (int)n;
            break;
        }
        size_t frames = (size_t)n / frame_bytes;

        if (frames == 0) {
            break;                      /* end of file */
        }
        if (channels == 1) {
            /* mono: body only; spread to [0, body] from the end backwards */
            for (size_t k = frames; k-- > 0;) {
                lr[2 * k + 1] = lr[k];
                lr[2 * k] = 0;
            }
        }
        bs_process(lr, frames);
        an.samples += (uint32_t)frames;

        int64_t now = k_uptime_get();

        if (now - last_progress >= PROGRESS_EVERY_MS) {
            uint8_t pr[9];

            last_progress = now;
            pr[0] = 0;                  /* kind: progress */
            sys_put_le32((uint32_t)((uint64_t)an.samples * 1000U / BS_SAMPLE_RATE), &pr[1]);
            sys_put_le32(total_ms, &pr[5]);
            err = ble_audio_respond(OP_ANALYZE_FILE, RESULT_MORE, pr, sizeof(pr));
        }
    }
    if (err == 0 && an.err == 0) {
        bs_flush();                     /* the last event */
    }
    if (err == 0) {
        err = an.err;
    }
    fs_close(&file);
    bs_release(BS_OWNER_FILE);
    ble_audio_set_transfer(false);

    uint32_t ms = (uint32_t)((uint64_t)an.samples * 1000U / BS_SAMPLE_RATE);

    sys_put_le32(ms, &end[0]);
    sys_put_le32(an.seq, &end[4]);
    for (int t = 0; t < BS_TYPE_COUNT; t++) {
        sys_put_le16(an.kept[t], &end[8 + 2 * t]);
    }
    if (err != -ENOTCONN) {
        ble_audio_respond(OP_ANALYZE_FILE, err, end, sizeof(end));
    }
    LOG_INF("Analysed %u s in %u s: %u events (%d)", ms / 1000,
            (uint32_t)((k_uptime_get() - t0) / 1000), an.seq, err);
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
        case OP_ANALYZE_FILE:
            analyze_file(&cmd.data[1], cmd.len - 1);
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
    uint8_t zero[20] = { 0 };

    while (1) {
        if (ble_audio_get_file_command(&cmd, K_FOREVER) == 0) {
            ble_audio_respond(cmd.data[0], -ENOTSUP, zero,
                              cmd.data[0] == OP_LIST_FILES ? 2 :
                              cmd.data[0] == OP_ANALYZE_FILE ? 20 : 4);
        }
    }
}

K_THREAD_DEFINE(file_tid, 1024, file_thread, NULL, NULL, NULL, 9, 0, 0);

#endif
