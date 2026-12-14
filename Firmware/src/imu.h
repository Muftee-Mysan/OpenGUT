#ifndef IMU_H
#define IMU_H

#include <stdbool.h>
#include <stdint.h>

#include <zephyr/devicetree.h>
#include <zephyr/toolchain.h>

/*
 * BHI360 IMU (v2 and v3 boards). The board overlay names its pins in /zephyr,user
 * (imu-reset-gpios, imu-int-gpios) and its bus as the imu-i2c alias; boards without
 * an IMU (v1) leave them out and the IMU code compiles to stubs.
 */
#if DT_HAS_ALIAS(imu_i2c) && DT_NODE_HAS_STATUS(DT_ALIAS(imu_i2c), okay) && \
    DT_NODE_HAS_PROP(DT_PATH(zephyr_user), imu_reset_gpios) && \
    DT_NODE_HAS_PROP(DT_PATH(zephyr_user), imu_int_gpios)
#define IMU_PRESENT 1
#else
#define IMU_PRESENT 0
#endif

/* Record kinds: [kind][u32 time, 1/64000 s][i16 x][i16 y][i16 z] */
#define IMU_KIND_ACCEL 0U        /* corrected accelerometer, raw counts (range / 32768 g) */
#define IMU_KIND_GYRO 1U         /* corrected gyroscope, raw counts (range / 32768 deg/s) */
#define IMU_KIND_GRAVITY 2U      /* gravity vector, accelerometer scale */
#define IMU_KIND_LINEAR_ACCEL 3U /* linear acceleration (gravity removed), accelerometer scale */
#define IMU_KIND_ANY_MOTION 4U   /* event, no values */
#define IMU_KIND_NO_MOTION 5U    /* event, no values */
#define IMU_KIND_ACCURACY 6U     /* x = BHI360 sensor id, y = calibration accuracy 0-3 */

/* Agreed defaults (Dec 2026): 100 Hz, +-4 g, +-250 deg/s, gravity 50 Hz, everything on */
#define IMU_DEFAULT_RATE_HZ 100U
#define IMU_DEFAULT_ACCEL_RANGE_G 4U
#define IMU_DEFAULT_GYRO_RANGE_DPS 250U
#define IMU_DEFAULT_GRAVITY_RATE_HZ 50U
#define IMU_STREAM_LINEAR_ACCEL BIT(0)
#define IMU_STREAM_MOTION_EVENTS BIT(1)
#define IMU_DEFAULT_STREAM_FLAGS (IMU_STREAM_LINEAR_ACCEL | IMU_STREAM_MOTION_EVENTS)

/* Who needs the sensors running (status users field) */
#define IMU_USER_RECORD BIT(0) /* Record mode: logged to <recording>_imu.csv */
#define IMU_USER_LIVE BIT(1)   /* live view over Bluetooth */

typedef enum {
    IMU_STATE_BOOTING = 0,   /* bring-up in progress */
    IMU_STATE_READY = 1,     /* firmware running, sensors off */
    IMU_STATE_STREAMING = 2, /* sensors on */
    IMU_STATE_ERROR = 3,     /* bring-up failed at init_stage */
    IMU_STATE_BUSY = 4,      /* self-test or calibration running: keep the device still */
    IMU_STATE_ABSENT = 5,    /* this board has no IMU, or config.json turned it off */
} imu_state_t;

/* Bring-up steps, reported in imu_status_t.init_stage */
typedef enum {
    IMU_STAGE_RESET_PIN = 1,
    IMU_STAGE_BUS = 2,
    IMU_STAGE_API_INIT = 3,
    IMU_STAGE_CHIP_ID = 4,
    IMU_STAGE_SOFT_RESET = 5,
    IMU_STAGE_HOST_INTERFACE = 6,
    IMU_STAGE_UPLOAD = 7,
    IMU_STAGE_BOOT = 8,
    IMU_STAGE_KERNEL = 9,
    IMU_STAGE_SENSOR_LIST = 10,
    IMU_STAGE_CALIBRATION = 11, /* stored orientation and offsets applied */
    IMU_STAGE_DONE = 12,
} imu_stage_t;

/* Calibration / test operations (status op field) */
typedef enum {
    IMU_OP_NONE = 0,
    IMU_OP_SELF_TEST = 1,
    IMU_OP_ACCEL_FOC = 2,      /* accel offsets; device still with the out-of-skin side up */
    IMU_OP_GYRO_CAL = 3,       /* gyro component re-trim + offsets; device still */
    IMU_OP_SAVE = 4,           /* store orientation + offsets in the nRF flash */
    IMU_OP_CLEAR = 5,          /* forget stored calibration, back to the chip axes */
    IMU_OP_ORIENTATION = 6,    /* apply an axis remap matrix */
} imu_op_t;

#define IMU_OP_RESULT_RUNNING 1

/* calib_flags */
#define IMU_CAL_STORED BIT(0)      /* a calibration record is in flash */
#define IMU_CAL_ORIENTATION BIT(1) /* a non-identity axis remap is active */
#define IMU_CAL_ACCEL_OFFSETS BIT(2)
#define IMU_CAL_GYRO_OFFSETS BIT(3)
#define IMU_CAL_GYRO_CRT BIT(4)

#define IMU_SELF_TEST_NOT_RUN 0xFFU

/* IMU Status characteristic payload (little endian); versions 1-2 match the IMU test app. */
typedef struct __packed {
    uint8_t version;
    uint8_t state;          /* imu_state_t */
    uint8_t init_stage;     /* imu_stage_t reached (or failed at) */
    int8_t last_result;     /* Bosch API result or -errno, 0 = ok */
    uint8_t sensor_error;   /* BHI360 error register */
    uint8_t product_id;     /* 0x89 */
    uint8_t chip_id;        /* 0x7A */
    uint8_t boot_status;
    uint16_t kernel_version;
    uint16_t accel_range_g;
    uint16_t gyro_range_dps;
    float accel_rate_hz;    /* actual output data rates */
    float gyro_rate_hz;
    uint32_t records_sent;  /* live view */
    uint32_t records_dropped;
    /* version 2 */
    float gravity_rate_hz;
    float linear_accel_rate_hz;
    uint8_t accuracy_accel; /* 0 unreliable .. 3 high */
    uint8_t accuracy_gyro;
    uint8_t op;             /* imu_op_t of the last operation */
    int8_t op_result;       /* 0 ok, IMU_OP_RESULT_RUNNING, negative error */
    uint8_t self_test_accel; /* BHI360_ST_* bits, 0 = passed, 0xFF = not run */
    uint8_t self_test_gyro;
    uint8_t calib_flags;
    uint8_t gyro_crt_status;
    int16_t accel_offset[3]; /* active FOC offsets (sensor units) */
    int16_t gyro_offset[3];
    uint8_t gyro_crt[3];
    int8_t orientation[9];   /* active axis remap, row-major: out = M * chip */
    /* version 3 (main firmware) */
    uint8_t users;           /* IMU_USER_* */
    uint8_t log_open;        /* 1 while <recording>_imu.csv is open */
    uint32_t log_records;    /* records written to the log since it opened */
    uint32_t log_dropped;    /* records lost because the card fell behind */
} imu_status_t;

#define IMU_STATUS_VERSION 3U

struct imu_stream_config {
    uint16_t rate_hz;          /* accel, gyro and linear acceleration */
    uint16_t accel_range_g;
    uint16_t gyro_range_dps;
    uint16_t gravity_rate_hz;  /* 0 = off */
    uint8_t flags;             /* IMU_STREAM_* */
};

/* Live-view sink (Bluetooth): called on the IMU thread for each record, then flush. */
typedef void (*imu_record_sink_t)(uint8_t kind, uint32_t ticks, int16_t x, int16_t y, int16_t z);
typedef void (*imu_flush_sink_t)(void);
typedef void (*imu_status_cb_t)(void);

/*
 * Starts the IMU thread: uploads the BHI360 firmware (~2 s) and applies the stored
 * calibration in the background. enabled = false (config.json "imu": false) keeps the
 * IMU in reset and reports IMU_STATE_ABSENT.
 */
int Imu_Init(bool enabled, const struct imu_stream_config *record_config);
bool Imu_Is_Present(void);

/* Sensors run while at least one user needs them. Live uses its own config unless recording. */
void Imu_Use(uint8_t user, bool on, const struct imu_stream_config *config);
void Imu_Set_Live_Sink(imu_record_sink_t record, imu_flush_sink_t flush, imu_status_cb_t status_changed);
void Imu_Count_Live(uint32_t sent, uint32_t dropped);

/* Calibration and tests; refused (-EBUSY) while recording. */
int Imu_Request_Op(imu_op_t op, const int8_t orientation[9]);
void Imu_Request_Reinit(void);

void Imu_Get_Status(imu_status_t *status);

#endif /* IMU_H */
