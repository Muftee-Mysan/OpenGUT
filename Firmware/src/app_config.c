#include <ctype.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <zephyr/sys/util.h>

#include "SD.h"
#include "app_config.h"
#include "imu.h"

#define CONFIG_PATH "/SD:/config.json"
#define CONFIG_BUFFER_SIZE 512

#define DEFAULT_SAMPLING_RATE 16000U
#define DEFAULT_RECORDING_FILE_NAME "rec"
#define DEFAULT_AUDIO_FILE_NAME "playback.wav"

static int find_json_key(const char *json, const char *key, const char **value_start)
{
    char pattern[48];
    const char *match;

    (void)snprintf(pattern, sizeof(pattern), "\"%s\"", key);
    match = strstr(json, pattern);
    if (match == NULL) {
        return -ENOENT;
    }

    match = strchr(match + strlen(pattern), ':');
    if (match == NULL) {
        return -EINVAL;
    }

    ++match;
    while ((*match != '\0') && isspace((unsigned char)*match)) {
        ++match;
    }

    *value_start = match;
    return 0;
}

static int parse_json_bool(const char *json, const char *key, bool *value)
{
    const char *value_start;
    int ret = find_json_key(json, key, &value_start);

    if (ret < 0) {
        return ret;
    }

    if (strncmp(value_start, "true", 4) == 0) {
        *value = true;
        return 0;
    }

    if (strncmp(value_start, "false", 5) == 0) {
        *value = false;
        return 0;
    }

    return -EINVAL;
}

static int parse_json_u32(const char *json, const char *key, uint32_t *value)
{
    const char *value_start;
    int ret = find_json_key(json, key, &value_start);

    if (ret < 0) {
        return ret;
    }

    if (!isdigit((unsigned char)*value_start)) {
        return -EINVAL;
    }

    *value = (uint32_t)strtoul(value_start, NULL, 10);
    return 0;
}

static int parse_json_string(const char *json, const char *key, char *buffer, size_t buffer_size)
{
    const char *value_start;
    const char *value_end;
    size_t value_length;
    int ret = find_json_key(json, key, &value_start);

    if (ret < 0) {
        return ret;
    }

    if (*value_start != '"') {
        return -EINVAL;
    }

    ++value_start;
    value_end = strchr(value_start, '"');
    if (value_end == NULL) {
        return -EINVAL;
    }

    value_length = (size_t)(value_end - value_start);
    if (value_length >= buffer_size) {
        return -ENOSPC;
    }

    memcpy(buffer, value_start, value_length);
    buffer[value_length] = '\0';
    return 0;
}

/* Missing keys keep their defaults; only malformed values are errors. */
static int optional(int ret)
{
    return (ret == -ENOENT) ? 0 : ret;
}

static int parse_operation_mode(const char *json, app_config_t *config)
{
    bool recording = false;
    bool playback = false;
    bool loopback = false;
    int ret;

    ret = optional(parse_json_bool(json, "recording", &recording));
    if (ret < 0) {
        return ret;
    }

    ret = optional(parse_json_bool(json, "playback", &playback));
    if (ret < 0) {
        return ret;
    }

    ret = optional(parse_json_bool(json, "loopback", &loopback));
    if (ret < 0) {
        return ret;
    }

    switch ((recording ? 1 : 0) + (playback ? 1 : 0) + (loopback ? 1 : 0)) {
    case 0:
        return 0;
    case 1:
        break;
    default:
        return -EINVAL;
    }

    if (recording) {
        config->mode = APP_MODE_RECORD;
    } else if (playback) {
        config->mode = APP_MODE_PLAYBACK;
    } else {
        config->mode = APP_MODE_LOOPBACK;
    }

    config->auto_start = true;
    return 0;
}

static int parse_microphones(const char *json, pdm_mics_t *microphones)
{
    char value[16];
    int ret = parse_json_string(json, "microphones", value, sizeof(value));

    if (ret < 0) {
        return optional(ret);
    }

    /* front_only / back_only are the names the PC app writes. */
    if (strcmp(value, "stereo") == 0) {
        *microphones = PDM_MICS_STEREO;
    } else if ((strcmp(value, "ambient_only") == 0) || (strcmp(value, "front_only") == 0)) {
        *microphones = PDM_MICS_AMBIENT_ONLY;
    } else if ((strcmp(value, "body_only") == 0) || (strcmp(value, "back_only") == 0)) {
        *microphones = PDM_MICS_BODY_ONLY;
    } else {
        return -EINVAL;
    }

    return 0;
}

static void set_defaults(app_config_t *config)
{
    memset(config, 0, sizeof(*config));
    config->mode = APP_MODE_RECORD;
    config->sampling_rate = DEFAULT_SAMPLING_RATE;
    config->microphones = PDM_MICS_STEREO;
    (void)strcpy(config->recording_file_name, DEFAULT_RECORDING_FILE_NAME);
    (void)strcpy(config->audio_file_name, DEFAULT_AUDIO_FILE_NAME);
    config->imu = true;
    config->imu_rate = IMU_DEFAULT_RATE_HZ;
    config->imu_accel_range = IMU_DEFAULT_ACCEL_RANGE_G;
    config->imu_gyro_range = IMU_DEFAULT_GYRO_RANGE_DPS;
}

static bool value_in(uint32_t value, const uint32_t *allowed, size_t count)
{
    for (size_t i = 0; i < count; i++) {
        if (value == allowed[i]) {
            return true;
        }
    }
    return false;
}

/* "imu", "imu_rate", "imu_accel_range", "imu_gyro_range"; missing keys keep the defaults. */
static int parse_imu(const char *json, app_config_t *config)
{
    static const uint32_t rates[] = { 25U, 50U, 100U, 200U, 400U };
    static const uint32_t accel_ranges[] = { 2U, 4U, 8U, 16U };
    static const uint32_t gyro_ranges[] = { 125U, 250U, 500U, 1000U, 2000U };
    int ret = optional(parse_json_bool(json, "imu", &config->imu));

    if (ret == 0) {
        ret = optional(parse_json_u32(json, "imu_rate", &config->imu_rate));
    }
    if (ret == 0) {
        ret = optional(parse_json_u32(json, "imu_accel_range", &config->imu_accel_range));
    }
    if (ret == 0) {
        ret = optional(parse_json_u32(json, "imu_gyro_range", &config->imu_gyro_range));
    }
    if (ret < 0) {
        return ret;
    }

    if (!value_in(config->imu_rate, rates, ARRAY_SIZE(rates)) ||
        !value_in(config->imu_accel_range, accel_ranges, ARRAY_SIZE(accel_ranges)) ||
        !value_in(config->imu_gyro_range, gyro_ranges, ARRAY_SIZE(gyro_ranges))) {
        return -EINVAL;
    }

    return 0;
}

int App_Config_Load(app_config_t *config)
{
    char json[CONFIG_BUFFER_SIZE];
    int ret;

    if (config == NULL) {
        return -EINVAL;
    }

    set_defaults(config);

    ret = SD_Read_File(CONFIG_PATH, json, sizeof(json));
    if (ret < 0) {
        /* No card or no config.json: run from the buttons with defaults. */
        return 0;
    }

    ret = parse_operation_mode(json, config);
    if (ret < 0) {
        return ret;
    }

    ret = optional(parse_json_u32(json, "sampling_rate", &config->sampling_rate));
    if (ret < 0) {
        return ret;
    }

    ret = PDM_Validate_Sample_Rate(config->sampling_rate);
    if (ret < 0) {
        return ret;
    }

    ret = parse_microphones(json, &config->microphones);
    if (ret < 0) {
        return ret;
    }

    ret = optional(parse_json_u32(json,
                                  "recording_duration_seconds",
                                  &config->recording_duration_seconds));
    if (ret < 0) {
        return ret;
    }

    ret = optional(parse_json_u32(json, "duration", &config->loopback_duration_ms));
    if (ret < 0) {
        return ret;
    }

    ret = optional(parse_json_string(json,
                                     "file_name",
                                     config->recording_file_name,
                                     sizeof(config->recording_file_name)));
    if (ret < 0) {
        return ret;
    }

    if (config->recording_file_name[0] == '\0') {
        (void)strcpy(config->recording_file_name, DEFAULT_RECORDING_FILE_NAME);
    }

    ret = optional(parse_json_string(json,
                                     "audio_file_name",
                                     config->audio_file_name,
                                     sizeof(config->audio_file_name)));
    if (ret < 0) {
        return ret;
    }

    if (config->audio_file_name[0] == '\0') {
        (void)strcpy(config->audio_file_name, DEFAULT_AUDIO_FILE_NAME);
    }

    return parse_imu(json, config);
}
