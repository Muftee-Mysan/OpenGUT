#ifndef IMU_H
#define IMU_H

#include <stdint.h>
#include <zephyr/toolchain.h>

/* Record kinds in the data stream: [kind][u32 time, 1/64000 s][i16 x][i16 y][i16 z] */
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

typedef enum {
    IMU_STATE_BOOTING = 0,   /* bring-up in progress */
    IMU_STATE_READY = 1,     /* firmware running, sensors off */
    IMU_STATE_STREAMING = 2, /* sensors on */
    IMU_STATE_ERROR = 3,     /* bring-up failed at init_stage */
    IMU_STATE_BUSY = 4,      /* self-test or calibration running: keep the device still */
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

/* Status characteristic payload (little endian) */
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
    uint32_t records_sent;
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
} imu_status_t;

#define IMU_STATUS_VERSION 2U

struct imu_stream_config {
    uint16_t rate_hz;          /* accel, gyro and linear acceleration */
    uint16_t accel_range_g;
    uint16_t gyro_range_dps;
    uint16_t gravity_rate_hz;  /* 0 = off */
    uint8_t flags;             /* IMU_STREAM_* */
};

int Imu_Init(void);
void Imu_Request_Start(const struct imu_stream_config *config);
void Imu_Request_Stop(void);
void Imu_Request_Reinit(void);
void Imu_Request_Op(imu_op_t op, const int8_t orientation[9]);
void Imu_Get_Status(imu_status_t *status);
void Imu_Count_Records(uint32_t sent, uint32_t dropped);

#endif
