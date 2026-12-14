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
#include "remote.h"

LOG_MODULE_REGISTER(ble_file, LOG_LEVEL_INF);

#define FILE_OP_READ 0x22U
#define FILE_RESULT_DATA 1
#define FILE_NAME_MAX 64U
#define FILE_READ_CHUNK 4096U      /* SD reads: whole clusters are fastest */
#define FILE_IN_FLIGHT 4U          /* notifications queued in the stack at once */
#define FILE_SEND_TIMEOUT_MS 3000  /* no completion for this long: link is gone */
#define FILE_THREAD_STACK 4096 /* FatFS keeps long file names on the stack */
#define FILE_THREAD_PRIORITY K_PRIO_PREEMPT(8) /* below audio, Bluetooth and commands */

struct file_request {
    struct bt_conn *conn;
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

int Ble_File_Read(struct bt_conn *conn, uint8_t request_id, uint32_t offset,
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
    request.request_id = request_id;
    request.offset = offset;
    atomic_set(&cancel, 0);
    k_sem_give(&start_sem);
    return 0;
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
                LOG_INF("Sending %s from %u", request.path, request.offset);
                ret = send_file(&request, &file, &bytes_sent);
                (void)fs_close(&file);
            }
        }

        if (ret != -ENOTCONN) {
            send_end(&request, ret, file_size, bytes_sent);
        }
        LOG_INF("%s: %u bytes in %lld ms (%d)", request.path, bytes_sent,
                k_uptime_get() - started, ret);

        bt_conn_unref(request.conn);
        request.conn = NULL;
        atomic_set(&busy, 0);
    }
}

K_THREAD_DEFINE(ble_file_tid, FILE_THREAD_STACK, file_thread, NULL, NULL, NULL,
                FILE_THREAD_PRIORITY, 0, 0);
