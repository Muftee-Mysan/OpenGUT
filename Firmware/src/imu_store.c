#include <errno.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/settings/settings.h>

#include "imu_store.h"

#define IMU_STORE_KEY "imu/cal"

static struct imu_calibration loaded;
static bool loaded_valid;

static int store_set(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg)
{
    struct imu_calibration value;

    if ((strcmp(key, "cal") != 0) || (len != sizeof(value))) {
        return 0;
    }

    if ((read_cb(cb_arg, &value, sizeof(value)) == (ssize_t)sizeof(value)) &&
        (value.magic == IMU_CAL_MAGIC) && (value.version == IMU_CAL_VERSION)) {
        loaded = value;
        loaded_valid = true;
    }

    return 0;
}

SETTINGS_STATIC_HANDLER_DEFINE(imu_store, "imu", NULL, store_set, NULL, NULL);

int Imu_Store_Init(void)
{
    int ret = settings_subsys_init();

    if (ret < 0) {
        return ret;
    }

    loaded_valid = false;
    return settings_load_subtree("imu");
}

bool Imu_Store_Load(struct imu_calibration *calibration)
{
    if (loaded_valid) {
        *calibration = loaded;
    }

    return loaded_valid;
}

int Imu_Store_Save(const struct imu_calibration *calibration)
{
    int ret = settings_save_one(IMU_STORE_KEY, calibration, sizeof(*calibration));

    if (ret == 0) {
        loaded = *calibration;
        loaded_valid = true;
    }

    return ret;
}

int Imu_Store_Clear(void)
{
    loaded_valid = false;

    return settings_delete(IMU_STORE_KEY);
}
