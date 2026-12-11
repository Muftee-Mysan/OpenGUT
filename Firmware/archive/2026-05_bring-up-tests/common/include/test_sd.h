#ifndef TEST_SD_H
#define TEST_SD_H

#include <stddef.h>

#define TEST_SD_SAMPLE_PATH "/SD:/opengut_test.txt"
#define TEST_SD_SAMPLE_TEXT "OpenGUT SD write/read test.\r\n"

int test_sd_init(void);
int test_sd_write_text(const char *path, const char *text);
int test_sd_read_text(const char *path, char *buffer, size_t buffer_size);
int test_sd_write_sample(void);
int test_sd_verify_sample(void);

#endif
