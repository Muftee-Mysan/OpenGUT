#include <errno.h>
#include <string.h>
#include <strings.h>

#include <ff.h>
#include <zephyr/fs/fs.h>
#include <zephyr/kernel.h>
#include <zephyr/storage/disk_access.h>

#include "SD.h"

#define SD_DISK_NAME "SD"
#define SD_MOUNT_POINT "/SD:"

static int sd_ready;
K_MUTEX_DEFINE(sd_init_lock);
static FATFS fat_fs;
static struct fs_mount_t sd_mount = {
    .type = FS_FATFS,
    .mnt_point = SD_MOUNT_POINT,
    .fs_data = &fat_fs,
    .storage_dev = (void *)SD_DISK_NAME,
    .flags = FS_MOUNT_FLAG_USE_DISK_ACCESS,
};

static int sd_init_locked(void)
{
    struct fs_statvfs stat;
    int ret;

    if (sd_ready == 1) {
        return 0;
    }

    ret = disk_access_init(SD_DISK_NAME);
    if (ret < 0) {
        return SD_INIT_ERR_DISK_ACCESS;
    }

    ret = fs_mount(&sd_mount);
    if ((ret < 0) && (ret != -EBUSY)) {
        return SD_INIT_ERR_MOUNT;
    }

    ret = fs_statvfs(SD_MOUNT_POINT, &stat);
    if (ret < 0) {
        return SD_INIT_ERR_STATVFS;
    }

    sd_ready = 1;
    return 0;
}

/* Several threads use the card (recorder, player, Bluetooth file list). */
int SD_Init(void)
{
    int ret;

    (void)k_mutex_lock(&sd_init_lock, K_FOREVER);
    ret = sd_init_locked();
    k_mutex_unlock(&sd_init_lock);

    return ret;
}

int SD_List_Files(const char *directory, const char *extension, sd_list_cb_t callback, void *context)
{
    struct fs_dir_t dir;
    struct fs_dirent entry;
    size_t extension_length = (extension != NULL) ? strlen(extension) : 0U;
    int count = 0;
    int ret = SD_Init();

    if (ret < 0) {
        return ret;
    }

    if (callback == NULL) {
        return -EINVAL;
    }

    fs_dir_t_init(&dir);
    ret = fs_opendir(&dir, directory);
    if (ret == -ENOENT) {
        return 0;
    }

    if (ret < 0) {
        return ret;
    }

    while (1) {
        size_t name_length;

        ret = fs_readdir(&dir, &entry);
        if ((ret < 0) || (entry.name[0] == '\0')) {
            break;
        }

        if (entry.type != FS_DIR_ENTRY_FILE) {
            continue;
        }

        name_length = strlen(entry.name);
        if ((extension_length > 0U) &&
            ((name_length <= extension_length) ||
             (strcasecmp(&entry.name[name_length - extension_length], extension) != 0))) {
            continue;
        }

        callback(entry.name, entry.size, context);
        ++count;
    }

    (void)fs_closedir(&dir);
    return (ret < 0) ? ret : count;
}

int SD_Make_Dir(const char *directory)
{
    int ret = SD_Init();

    if (ret < 0) {
        return ret;
    }

    ret = fs_mkdir(directory);
    return (ret == -EEXIST) ? 0 : ret;
}

int SD_File_Size(const char *path, size_t *size)
{
    struct fs_dirent entry;
    int ret = SD_Init();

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

    *size = entry.size;
    return 0;
}

int SD_Read_File(const char *path, char *buffer, size_t buffer_size)
{
    struct fs_file_t file;
    ssize_t bytes_read;
    int ret = SD_Init();

    if (ret < 0) {
        return ret;
    }

    if ((path == NULL) || (buffer == NULL) || (buffer_size == 0U)) {
        return -EINVAL;
    }

    fs_file_t_init(&file);

    ret = fs_open(&file, path, FS_O_READ);
    if (ret < 0) {
        return ret;
    }

    bytes_read = fs_read(&file, buffer, buffer_size - 1U);
    if (bytes_read < 0) {
        (void)fs_close(&file);
        return (int)bytes_read;
    }

    buffer[bytes_read] = '\0';

    ret = fs_close(&file);
    if (ret < 0) {
        return ret;
    }

    return (int)bytes_read;
}
