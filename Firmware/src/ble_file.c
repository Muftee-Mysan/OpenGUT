/*
 * SD card downloads over Bluetooth. Based on Lithira Budvin's file_service.c
 * (Firmware-OTA, ota-app-control branch).
 *
 * Read file (opcode 0x22, arguments [u32 offset][name]):
 *   data     result 1  [u32 offset][bytes...]   as many as the MTU allows
 *   end      result 0  [u32 file size][u32 bytes sent]
 *   error    negative errno, same payload
 * Starting at an offset lets the app resume a transfer after a disconnect.
 *
 * Analyse file (opcode 0x25, arguments [name]): runs the bowel-sound
 * classifier (bs_classify.c) on a 16 kHz 16-bit WAV, faster than real time:
 *   progress result 1  [0][u32 ms analysed][u32 total ms]   every 0.5 s
 *   event    result 1  [1][BS_MSG_LEN-byte event, bs_classify.h]
 *   end      result 0  [u32 ms analysed][u32 events][u16 x 6 kept per type]
 *                      [u32 analysis time, ms][u32 classifier CPU, ms]
 *                      [u32 card reads, ms]; negative errno on error
 *
 * Notifications go out with bt_gatt_notify_cb and a few packets in flight,
 * so the link stays full without spinning on -ENOMEM.
 */

#include "ble_file.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>

#include "ble.h"
#include "bs_classify.h"
#include "remote.h"

LOG_MODULE_REGISTER(ble_file, LOG_LEVEL_INF);

#define FILE_OP_READ 0x22U
#define FILE_OP_ANALYZE 0x25U
#define ANALYZE_PROGRESS_MS 500
#define FILE_RESULT_DATA 1
#define FILE_NAME_MAX 64U
#define FILE_READ_CHUNK 4096U      /* SD reads: whole clusters are fastest */
#define FILE_IN_FLIGHT 4U          /* notifications queued in the stack at once */
#define FILE_SEND_TIMEOUT_MS 3000  /* no completion for this long: link is gone */
#define FILE_THREAD_STACK 4096 /* FatFS keeps long file names on the stack */
#define FILE_THREAD_PRIORITY K_PRIO_PREEMPT(8) /* below audio, Bluetooth and commands */

struct file_request {
    struct bt_conn *conn;
    uint8_t op;
    uint8_t request_id;
    uint32_t offset;
    char path[sizeof("/SD:/") + FILE_NAME_MAX];
};

static atomic_t busy;
static atomic_t cancel;
static struct file_request request;
static K_SEM_DEFINE(start_sem, 0, 1);
static struct k_sem in_flight;

/* Names from the app: a file in the card root or in REC/, nothing else. */
static int make_path(const uint8_t *name, size_t length, char *path, size_t path_size)
{
    char file_name[FILE_NAME_MAX + 1];
    const char *slash;

    if ((length == 0U) || (length > FILE_NAME_MAX) || (memchr(name, '\0', length) != NULL)) {
        return -EINVAL;
    }
    memcpy(file_name, name, length);
    file_name[length] = '\0';

    if ((file_name[0] == '/') || (strchr(file_name, '\\') != NULL) ||
        (strstr(file_name, "..") != NULL)) {
        return -EINVAL;
    }
    slash = strchr(file_name, '/');
    if ((slash != NULL) &&
        ((strncasecmp(file_name, "REC/", 4) != 0) || (strchr(slash + 1, '/') != NULL))) {
        return -EINVAL;
    }

    (void)snprintf(path, path_size, "/SD:/%s", file_name);
    return 0;
}

int Ble_File_Size(const uint8_t *name, size_t name_length, uint32_t *size)
{
    char path[sizeof("/SD:/") + FILE_NAME_MAX];
    struct fs_dirent entry;
    int ret = make_path(name, name_length, path, sizeof(path));

    if (ret < 0) {
        return ret;
    }
    ret = fs_stat(path, &entry);
    if (ret < 0) {
        return ret;
    }
    if (entry.type != FS_DIR_ENTRY_FILE) {
        return -EISDIR;
    }
    *size = (uint32_t)entry.size;
    return 0;
}

static int start_request(struct bt_conn *conn, uint8_t op, uint8_t request_id, uint32_t offset,
                         const uint8_t *name, size_t name_length)
{
    int ret;

    if (Remote_Is_Running()) {
        return -EBUSY; /* the recorder or player has the card */
    }
    if (!atomic_cas(&busy, 0, 1)) {
        return -EBUSY; /* one transfer at a time */
    }

    ret = make_path(name, name_length, request.path, sizeof(request.path));
    if (ret < 0) {
        atomic_set(&busy, 0);
        return ret;
    }

    request.conn = bt_conn_ref(conn);
    request.op = op;
    request.request_id = request_id;
    request.offset = offset;
    atomic_set(&cancel, 0);
    k_sem_give(&start_sem);
    return 0;
}

int Ble_File_Read(struct bt_conn *conn, uint8_t request_id, uint32_t offset,
                  const uint8_t *name, size_t name_length)
{
    return start_request(conn, FILE_OP_READ, request_id, offset, name, name_length);
}

int Ble_File_Analyze(struct bt_conn *conn, uint8_t request_id, const uint8_t *name,
                     size_t name_length)
{
    return start_request(conn, FILE_OP_ANALYZE, request_id, 0U, name, name_length);
}

void Ble_File_Cancel(void)
{
    atomic_set(&cancel, 1);
}

bool Ble_File_Busy(void)
{
    return atomic_get(&busy) != 0;
}

static void sent(struct bt_conn *conn, void *user_data)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(user_data);
    k_sem_give(&in_flight);
}

static void send_end(const struct file_request *req, int result, uint32_t file_size, uint32_t bytes_sent)
{
    uint8_t message[3U + 8U];

    message[0] = FILE_OP_READ;
    message[1] = req->request_id;
    message[2] = (uint8_t)(int8_t)CLAMP(result, INT8_MIN, INT8_MAX);
    sys_put_le32(file_size, &message[3]);
    sys_put_le32(bytes_sent, &message[7]);
    (void)k_sem_take(&in_flight, K_MSEC(FILE_SEND_TIMEOUT_MS));
    if (Ble_Response_Notify(req->conn, message, sizeof(message), sent, NULL) < 0) {
        k_sem_give(&in_flight);
    }
}

/* Sends the file; returns 0 at the end of the file or a negative errno. */
static int send_file(const struct file_request *req, struct fs_file_t *file,
                     uint32_t *bytes_sent)
{
    /* One transfer at a time: static, off the thread stack. */
    static uint8_t buffer[FILE_READ_CHUNK];
    static uint8_t message[3U + 4U + BLE_RESPONSE_MAX_DATA];
    uint32_t position = req->offset;
    int ret;

    ret = fs_seek(file, (off_t)req->offset, FS_SEEK_SET);
    if (ret < 0) {
        return ret;
    }

    message[0] = FILE_OP_READ;
    message[1] = req->request_id;
    message[2] = FILE_RESULT_DATA;

    for (;;) {
        ssize_t got = fs_read(file, buffer, sizeof(buffer));

        if (got < 0) {
            return (int)got;
        }
        if (got == 0) {
            return 0;
        }

        for (size_t done = 0U; done < (size_t)got;) {
            size_t room = Ble_Response_Max(req->conn);
            size_t chunk;

            if (atomic_get(&cancel)) {
                return -EINTR;
            }
            if (Remote_Is_Running()) {
                return -EBUSY; /* a mode started: the recorder gets the card */
            }
            if (room <= 7U) {
                return -ENOTCONN;
            }
            chunk = MIN((size_t)got - done, MIN(room - 7U, (size_t)BLE_RESPONSE_MAX_DATA));

            sys_put_le32(position, &message[3]);
            memcpy(&message[7], &buffer[done], chunk);

            if (k_sem_take(&in_flight, K_MSEC(FILE_SEND_TIMEOUT_MS)) != 0) {
                return -ETIMEDOUT;
            }
            ret = Ble_Response_Notify(req->conn, message, 7U + chunk, sent, NULL);
            if (ret < 0) {
                k_sem_give(&in_flight);
                return ret;
            }

            done += chunk;
            position += (uint32_t)chunk;
            *bytes_sent += (uint32_t)chunk;
        }
    }
}

/* One Response message for the current request, flow-controlled like the
 * file data. */
static int send_msg(const struct file_request *req, int result, const uint8_t *payload, size_t len)
{
    static uint8_t message[3U + 64U];
    int ret;

    if (len > sizeof(message) - 3U) {
        return -EMSGSIZE;
    }
    message[0] = req->op;
    message[1] = req->request_id;
    message[2] = (uint8_t)(int8_t)CLAMP(result, INT8_MIN, INT8_MAX);
    memcpy(&message[3], payload, len);

    if (k_sem_take(&in_flight, K_MSEC(FILE_SEND_TIMEOUT_MS)) != 0) {
        return -ETIMEDOUT;
    }
    ret = Ble_Response_Notify(req->conn, message, 3U + len, sent, NULL);
    if (ret < 0) {
        k_sem_give(&in_flight);
    }
    return ret;
}

/* ---- File analysis (bowel-sound classifier) ----------------------------- */

static struct {
    const struct file_request *req;
    uint32_t seq;
    uint32_t samples;
    uint16_t kept[BS_TYPE_COUNT];
    int err; /* first failed send */
    uint64_t classify_cycles; /* inside bs_process(), sends of events included */
    uint64_t read_cycles;
} an;

static void on_file_event(const struct bs_event *ev, void *user)
{
    uint8_t m[1U + BS_MSG_LEN];
    int ret;

    ARG_UNUSED(user);
    if ((ev->reject == BS_KEPT) && (ev->type < BS_TYPE_COUNT)) {
        an.kept[ev->type]++;
    }
    m[0] = 1U; /* kind: event */
    bs_pack_event(&m[1], ev, 0U, ++an.seq,
                  (uint32_t)((uint64_t)an.samples * 1000U / BS_SAMPLE_RATE), an.kept);
    ret = send_msg(an.req, FILE_RESULT_DATA, m, sizeof(m));
    if ((ret < 0) && (an.err == 0)) {
        an.err = ret;
    }
}

/* Finds the format and the audio of a WAV file (Lithira's wav_open). Returns
 * the offset of the samples, or a negative errno. */
static int wav_open(struct fs_file_t *f, int *channels)
{
    uint8_t h[12], ch[8], fmt[16];
    bool have_fmt = false;
    int rate = 0, bits = 0;

    if ((fs_read(f, h, 12) != 12) || memcmp(h, "RIFF", 4) || memcmp(&h[8], "WAVE", 4)) {
        return -EINVAL;
    }
    while (fs_read(f, ch, 8) == 8) {
        uint32_t len = sys_get_le32(&ch[4]);
        off_t here = fs_tell(f);

        if (!memcmp(ch, "fmt ", 4)) {
            if ((len < 16U) || (fs_read(f, fmt, 16) != 16)) {
                return -EINVAL;
            }
            *channels = sys_get_le16(&fmt[2]);
            rate = (int)sys_get_le32(&fmt[4]);
            bits = sys_get_le16(&fmt[14]);
            have_fmt = true;
        } else if (!memcmp(ch, "data", 4)) {
            if (!have_fmt || (rate != BS_SAMPLE_RATE) || (bits != 16) ||
                (*channels < 1) || (*channels > 2)) {
                return -ENOTSUP; /* not a 16 kHz 16-bit recording */
            }
            return (int)here;
        }
        if (fs_seek(f, here + (off_t)len + (off_t)(len & 1U), FS_SEEK_SET)) {
            break;
        }
    }
    return -EINVAL;
}

#define ANALYZE_FRAMES 1024U

static int analyze_file(const struct file_request *req, struct fs_file_t *file, uint32_t file_size)
{
    static int16_t lr[2U * ANALYZE_FRAMES]; /* [ambient, body] */
    struct bs_params params;
    int channels = 2;
    int data_at = wav_open(file, &channels);
    int64_t last_progress = 0;
    int ret = 0;

    if (data_at < 0) {
        return data_at;
    }
    if (!bs_claim(BS_OWNER_FILE)) {
        return -EBUSY; /* the live classifier has it */
    }

    /* The whole rest of the file: a recording cut short may have an
     * out-of-date header. */
    uint32_t frame_bytes = 2U * (uint32_t)channels;
    uint32_t total_ms = (uint32_t)((uint64_t)((file_size - (uint32_t)data_at) / frame_bytes) *
                                   1000U / BS_SAMPLE_RATE);

    memset(&an, 0, sizeof(an));
    an.req = req;
    bs_default_params(&params);
    params.use_ambient = (channels == 2);
    bs_reset(&params, on_file_event, NULL);
    LOG_INF("Analysing %s (%u s, %d ch)", req->path, total_ms / 1000U, channels);

    while ((ret == 0) && (an.err == 0)) {
        if (atomic_get(&cancel)) {
            ret = -EINTR;
            break;
        }
        if (Remote_Is_Running()) {
            ret = -EBUSY; /* a mode started: the recorder gets the card */
            break;
        }
        uint32_t t0 = k_cycle_get_32();
        ssize_t n = fs_read(file, lr, frame_bytes * ANALYZE_FRAMES);

        an.read_cycles += k_cycle_get_32() - t0;

        if (n < 0) {
            ret = (int)n;
            break;
        }
        size_t frames = (size_t)n / frame_bytes;

        if (frames == 0U) {
            break; /* end of the file */
        }
        if (channels == 1) {
            /* mono = body only: spread to [0, body], from the end backwards */
            for (size_t k = frames; k-- > 0U;) {
                lr[2U * k + 1U] = lr[k];
                lr[2U * k] = 0;
            }
        }
        t0 = k_cycle_get_32();
        bs_process(lr, frames);
        an.classify_cycles += k_cycle_get_32() - t0;
        an.samples += (uint32_t)frames;

        int64_t now = k_uptime_get();

        if (now - last_progress >= ANALYZE_PROGRESS_MS) {
            uint8_t pr[9];

            last_progress = now;
            pr[0] = 0U; /* kind: progress */
            sys_put_le32((uint32_t)((uint64_t)an.samples * 1000U / BS_SAMPLE_RATE), &pr[1]);
            sys_put_le32(total_ms, &pr[5]);
            ret = send_msg(req, FILE_RESULT_DATA, pr, sizeof(pr));
        }
    }
    if ((ret == 0) && (an.err == 0)) {
        bs_flush(); /* the event still open */
    }
    bs_release(BS_OWNER_FILE);
    return (ret != 0) ? ret : an.err;
}

static void analyze_end(const struct file_request *req, int result, int64_t elapsed_ms)
{
    uint8_t end[4U + 4U + 2U * BS_TYPE_COUNT + 12U];

    sys_put_le32((uint32_t)((uint64_t)an.samples * 1000U / BS_SAMPLE_RATE), &end[0]);
    sys_put_le32(an.seq, &end[4]);
    for (int t = 0; t < BS_TYPE_COUNT; t++) {
        sys_put_le16(an.kept[t], &end[8 + 2 * t]);
    }
    sys_put_le32((uint32_t)elapsed_ms, &end[8 + 2 * BS_TYPE_COUNT]);
    sys_put_le32((uint32_t)k_cyc_to_ms_floor64(an.classify_cycles), &end[12 + 2 * BS_TYPE_COUNT]);
    sys_put_le32((uint32_t)k_cyc_to_ms_floor64(an.read_cycles), &end[16 + 2 * BS_TYPE_COUNT]);
    (void)send_msg(req, result, end, sizeof(end));
}

static void file_thread(void *p1, void *p2, void *p3)
{
    ARG_UNUSED(p1);
    ARG_UNUSED(p2);
    ARG_UNUSED(p3);

    for (;;) {
        struct fs_file_t file;
        struct fs_dirent entry;
        uint32_t file_size = 0U;
        uint32_t bytes_sent = 0U;
        int64_t started;
        int ret;

        (void)k_sem_take(&start_sem, K_FOREVER);
        k_sem_init(&in_flight, FILE_IN_FLIGHT, FILE_IN_FLIGHT);
        started = k_uptime_get();

        ret = fs_stat(request.path, &entry);
        if (ret == 0) {
            file_size = (uint32_t)entry.size;
            ret = (entry.type == FS_DIR_ENTRY_FILE) ? 0 : -EISDIR;
        }
        if ((ret == 0) && (request.offset > file_size)) {
            ret = -EINVAL;
        }

        if (ret == 0) {
            fs_file_t_init(&file);
            ret = fs_open(&file, request.path, FS_O_READ);
            if (ret == 0) {
                if (request.op == FILE_OP_ANALYZE) {
                    memset(&an, 0, sizeof(an));
                    ret = analyze_file(&request, &file, file_size);
                } else {
                    LOG_INF("Sending %s from %u", request.path, request.offset);
                    ret = send_file(&request, &file, &bytes_sent);
                }
                (void)fs_close(&file);
            }
        }

        if (request.op == FILE_OP_ANALYZE) {
            if (ret != -ENOTCONN) {
                analyze_end(&request, ret, k_uptime_get() - started);
            }
            LOG_INF("%s: analysed %u ms in %lld ms, %u events (%d)", request.path,
                    (uint32_t)((uint64_t)an.samples * 1000U / BS_SAMPLE_RATE),
                    k_uptime_get() - started, an.seq, ret);
        } else {
            if (ret != -ENOTCONN) {
                send_end(&request, ret, file_size, bytes_sent);
            }
            LOG_INF("%s: %u bytes in %lld ms (%d)", request.path, bytes_sent,
                    k_uptime_get() - started, ret);
        }

        bt_conn_unref(request.conn);
        request.conn = NULL;
        atomic_set(&busy, 0);
    }
}

K_THREAD_DEFINE(ble_file_tid, FILE_THREAD_STACK, file_thread, NULL, NULL, NULL,
                FILE_THREAD_PRIORITY, 0, 0);
