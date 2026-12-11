#include <errno.h>
#include <string.h>

#include <ff.h>
#include <zephyr/fs/fs.h>
#include <zephyr/storage/disk_access.h>

#include "test_sd.h"

#define SD_DISK_NAME "SD"
#define SD_MOUNT_POINT "/SD:"

static int sd_ready;
static FATFS fat_fs;
static struct fs_mount_t sd_mount = {
    .type = FS_FATFS,
    .mnt_point = SD_MOUNT_POINT,
    .fs_data = &fat_fs,
    .storage_dev = (void *)SD_DISK_NAME,
    .flags = FS_MOUNT_FLAG_USE_DISK_ACCESS,
};

int test_sd_init(void)
{
    struct fs_statvfs stat;
    int ret;

    if (sd_ready == 1) {
        return 0;
    }

    ret = disk_access_init(SD_DISK_NAME);
    if (ret < 0) {
        return ret;
    }

    ret = fs_mount(&sd_mount);
    if ((ret < 0) && (ret != -EBUSY)) {
        return ret;
    }

    ret = fs_statvfs(SD_MOUNT_POINT, &stat);
    if (ret < 0) {
        return ret;
    }

    sd_ready = 1;
    return 0;
}

int test_sd_write_text(const char *path, const char *text)
{
    struct fs_file_t file;
    size_t len;
    ssize_t written;
    int ret;

    if ((path == NULL) || (text == NULL)) {
        return -EINVAL;
    }

    ret = test_sd_init();
    if (ret < 0) {
        return ret;
    }

    len = strlen(text);
    fs_file_t_init(&file);

    ret = fs_open(&file, path, FS_O_CREATE | FS_O_WRITE | FS_O_TRUNC);
    if (ret < 0) {
        return ret;
    }

    written = fs_write(&file, text, len);
    if (written < 0) {
        (void)fs_close(&file);
        return (int)written;
    }

    if ((size_t)written != len) {
        (void)fs_close(&file);
        return -ENOSPC;
    }

    ret = fs_sync(&file);
    if (ret < 0) {
        (void)fs_close(&file);
        return ret;
    }

    return fs_close(&file);
}

int test_sd_read_text(const char *path, char *buffer, size_t buffer_size)
{
    struct fs_file_t file;
    ssize_t bytes_read;
    int ret;

    if ((path == NULL) || (buffer == NULL) || (buffer_size == 0U)) {
        return -EINVAL;
    }

    ret = test_sd_init();
    if (ret < 0) {
        return ret;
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

int test_sd_write_sample(void)
{
    return test_sd_write_text(TEST_SD_SAMPLE_PATH, TEST_SD_SAMPLE_TEXT);
}

int test_sd_verify_sample(void)
{
    char buffer[80];
    int ret = test_sd_read_text(TEST_SD_SAMPLE_PATH, buffer, sizeof(buffer));

    if (ret < 0) {
        return ret;
    }

    return strcmp(buffer, TEST_SD_SAMPLE_TEXT) == 0 ? 0 : -EIO;
}
