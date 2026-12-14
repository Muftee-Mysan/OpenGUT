#ifndef APP_CONFIG_H
#define APP_CONFIG_H

#include <stdbool.h>
#include <stdint.h>

#include "PDM.h"

#define APP_CONFIG_NAME_MAX_LEN 64U

typedef enum {
    APP_MODE_RECORD = 0,
    APP_MODE_LOOPBACK,
    APP_MODE_PLAYBACK,
    APP_MODE_COUNT,
} app_mode_t;

typedef struct {
    bool auto_start;                 /* config.json selected a mode: run it at power-on */
    app_mode_t mode;
    uint32_t sampling_rate;
    pdm_mics_t microphones;
    uint32_t recording_duration_seconds; /* 0 = record until Switch 2 */
    uint32_t loopback_duration_ms;       /* 0 = loop back until Switch 2 */
    char recording_file_name[APP_CONFIG_NAME_MAX_LEN];
    char audio_file_name[APP_CONFIG_NAME_MAX_LEN];
    bool imu;                        /* log the IMU with every recording (boards with an IMU) */
    uint32_t imu_rate;               /* Hz: 25, 50, 100, 200 or 400 */
    uint32_t imu_accel_range;        /* g: 2, 4, 8 or 16 */
    uint32_t imu_gyro_range;         /* deg/s: 125, 250, 500, 1000 or 2000 */
} app_config_t;

/*
 * Fills config with defaults, then overrides them from /SD:/config.json.
 * A missing card or file is not an error (defaults are kept, no auto start);
 * a file that exists but holds invalid values returns a negative errno.
 */
int App_Config_Load(app_config_t *config);

#endif /* APP_CONFIG_H */
