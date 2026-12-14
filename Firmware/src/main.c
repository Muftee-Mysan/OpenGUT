#include <stdint.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#include <time.h>

#include <zephyr/kernel.h>
#include <mdk/nrf52840.h>

#include "PDM.h"
#include "Playback.h"
#include "app_config.h"
#include "ble.h"
#include "imu.h"
#include "imu_log.h"
#include "ota.h"
#include "led.h"
#include "phone_stream.h"
#include "remote.h"
#include "switches.h"

#define STARTUP_LED_ON_MS 500U
#define ERROR_BLINK_ON_MS 150U
#define ERROR_BLINK_OFF_MS 250U
#define ERROR_BLINK_COUNT 5U
#define STATUS_BLINK_ON_MS 150U
#define STATUS_BLINK_OFF_MS 150U
#define MODE_FLASH_COUNT 3U
#define MODE_FLASH_ON_MS 150U
#define MODE_FLASH_OFF_MS 150U
#define SW1_SHORT_PRESS 1U
#define SW1_LONG_PRESS 2U
#define SW1_LONG_PRESS_MS 700U
#define SWITCH_POLL_MS 20U
#define CONFIG_ERROR_LED 4U
#define BLE_LED 4U
#define FILE_PATH_MAX_LEN 80U
#define VDD_OUTPUT_TARGET (UICR_REGOUT0_VOUT_3V0 << UICR_REGOUT0_VOUT_Pos)

typedef struct {
    uint32_t duration_ms; /* 0 = run until Switch 2 */
    int64_t started_at;
} stop_context_t;

static app_config_t config;
static volatile bool blink_active;
static volatile uint8_t blinking_led;
K_THREAD_STACK_DEFINE(status_blink_stack, 512);
static struct k_thread status_blink_thread;

static void nvmc_wait_ready(void)
{
    while (NRF_NVMC->READY == NVMC_READY_READY_Busy) {
    }
}

static int configure_vdd_output_3v0(void)
{
    uint32_t regout0 = NRF_UICR->REGOUT0;
    uint32_t current_vdd = regout0 & UICR_REGOUT0_VOUT_Msk;

    if (current_vdd == VDD_OUTPUT_TARGET) {
        return 0;
    }

    /*
     * UICR writes can only clear bits from 1 to 0. Moving from a lower
     * voltage code to 3.0 V would require erasing the full UICR page, which
     * we avoid here because it can affect unrelated configuration.
     */
    if ((current_vdd & VDD_OUTPUT_TARGET) != VDD_OUTPUT_TARGET) {
        return -ENOTSUP;
    }

    nvmc_wait_ready();
    NRF_NVMC->CONFIG = NVMC_CONFIG_WEN_Wen << NVMC_CONFIG_WEN_Pos;
    nvmc_wait_ready();

    NRF_UICR->REGOUT0 = (regout0 & ~UICR_REGOUT0_VOUT_Msk) | VDD_OUTPUT_TARGET;
    nvmc_wait_ready();

    NRF_NVMC->CONFIG = NVMC_CONFIG_WEN_Ren << NVMC_CONFIG_WEN_Pos;
    nvmc_wait_ready();

    NVIC_SystemReset();
    return 0;
}

static uint8_t mode_led(app_mode_t mode)
{
    return (uint8_t)mode + 1U;
}

static void status_blink_thread_entry(void *arg1, void *arg2, void *arg3)
{
    ARG_UNUSED(arg1);
    ARG_UNUSED(arg2);
    ARG_UNUSED(arg3);

    while (1) {
        if (blink_active) {
            (void)Led_Set_Only(blinking_led, start);
            k_sleep(K_MSEC(STATUS_BLINK_ON_MS));
            (void)Led_Set_Only(blinking_led, stop);
            k_sleep(K_MSEC(STATUS_BLINK_OFF_MS));
        } else {
            k_sleep(K_MSEC(SWITCH_POLL_MS));
        }
    }
}

static void status_blink_start(uint8_t led_number)
{
    blinking_led = led_number;
    blink_active = true;
}

static void status_blink_stop(void)
{
    blink_active = false;

    /*
     * Let the blink thread finish any in-flight off transition before
     * the caller drives the LEDs again.
     */
    k_sleep(K_MSEC(STATUS_BLINK_OFF_MS));
}

static int show_selected_mode(app_mode_t mode)
{
    return Led_Set_Only(mode_led(mode), start);
}

static int flash_selected_mode(app_mode_t mode, uint32_t flash_count)
{
    uint8_t led_number = mode_led(mode);

    for (uint32_t flash = 0U; flash < flash_count; ++flash) {
        int ret = Led_Set_Only(led_number, start);
        if (ret < 0) {
            return ret;
        }

        k_sleep(K_MSEC(MODE_FLASH_ON_MS));

        ret = Led_Set_Only(led_number, stop);
        if (ret < 0) {
            return ret;
        }

        k_sleep(K_MSEC(MODE_FLASH_OFF_MS));
    }

    return show_selected_mode(mode);
}

static void error_blink(uint8_t led_number)
{
    for (uint32_t blink = 0U; blink < ERROR_BLINK_COUNT; ++blink) {
        (void)Led_Set_Only(led_number, start);
        k_sleep(K_MSEC(ERROR_BLINK_ON_MS));
        (void)Led_Set_Only(led_number, stop);
        k_sleep(K_MSEC(ERROR_BLINK_OFF_MS));
    }
}

static void wait_for_switch_release(uint8_t switch_number)
{
    while (Switch_Is_Down(switch_number)) {
        k_sleep(K_MSEC(SWITCH_POLL_MS));
    }
}

static uint8_t read_sw1_action(void)
{
    uint32_t pressed_ms = 0U;

    while (Switch_Is_Down(1U)) {
        k_sleep(K_MSEC(SWITCH_POLL_MS));
        pressed_ms += SWITCH_POLL_MS;
    }

    return (pressed_ms >= SW1_LONG_PRESS_MS) ? SW1_LONG_PRESS : SW1_SHORT_PRESS;
}

static app_mode_t next_mode(app_mode_t mode)
{
    return (app_mode_t)(((uint32_t)mode + 1U) % APP_MODE_COUNT);
}

static app_mode_t previous_mode(app_mode_t mode)
{
    return (app_mode_t)(((uint32_t)mode + APP_MODE_COUNT - 1U) % APP_MODE_COUNT);
}

/* Stops on a Switch 2 press, a Stop from the app, or once the configured duration has elapsed. */
static bool stop_requested(void *context)
{
    stop_context_t *stop_context = context;

    if (Switch_Pressed(2U) || Remote_Take_Stop()) {
        return true;
    }

    return (stop_context->duration_ms > 0U) &&
           ((k_uptime_get() - stop_context->started_at) >= stop_context->duration_ms);
}

static int run_record_mode(stop_context_t *stop_context)
{
    char file_path[FILE_PATH_MAX_LEN];
    struct tm local_time;
    bool have_time = Remote_Get_Local_Time(&local_time);
    int ret = PDM_Next_Record_Path(config.recording_file_name,
                                   have_time ? &local_time : NULL,
                                   file_path,
                                   sizeof(file_path));

    if (ret < 0) {
        return ret;
    }

    ret = PDM_Record_Start(file_path);
    if (ret < 0) {
        return ret;
    }

    /* IMU rows go to <file>_imu.csv while the WAV records (no-op without an IMU). */
    Imu_Use(IMU_USER_RECORD, true, NULL);

    stop_context->duration_ms = config.recording_duration_seconds * 1000U;
    stop_context->started_at = k_uptime_get();

    /* The capture thread records; it also ends early on a card write error. */
    while (PDM_Is_Recording() && !stop_requested(stop_context)) {
        k_sleep(K_MSEC(SWITCH_POLL_MS));
    }

    Imu_Use(IMU_USER_RECORD, false, NULL);
    return PDM_Record_Stop();
}

static int run_loopback_mode(stop_context_t *stop_context)
{
    int ret = PDM_Loopback_Start();

    if (ret < 0) {
        return ret;
    }

    stop_context->duration_ms = config.loopback_duration_ms;
    stop_context->started_at = k_uptime_get();

    while (!stop_requested(stop_context)) {
        k_sleep(K_MSEC(SWITCH_POLL_MS));
    }

    return PDM_Loopback_Stop();
}

static int run_playback_mode(stop_context_t *stop_context)
{
    char file_name[APP_CONFIG_NAME_MAX_LEN];
    char file_path[FILE_PATH_MAX_LEN];

    /* The file chosen in the app, else the one from config.json. */
    Remote_Get_Playback_File(file_name, sizeof(file_name));
    (void)snprintf(file_path, sizeof(file_path), "/SD:/%s", file_name);
    stop_context->duration_ms = 0U;
    stop_context->started_at = k_uptime_get();
    return Playback_Play_Wav_Until(file_path, stop_requested, stop_context);
}

static int run_phone_stream_mode(stop_context_t *stop_context)
{
    stop_context->duration_ms = 0U;
    stop_context->started_at = k_uptime_get();
    return Phone_Stream_Run(stop_requested, stop_context, Ble_Send_Phone_Credits);
}

/* phone_stream: Playback with audio streamed from the app instead of an SD file. */
static int run_mode(app_mode_t mode, bool phone_stream)
{
    stop_context_t stop_context;
    int ret;

    Switches_Clear_All();
    (void)Remote_Take_Stop();
    wait_for_switch_release(2U);

    if (ota_busy()) {
        /* A firmware upload writes the flash, which stalls the CPU: no modes meanwhile. */
        Remote_Set_Last_Result(-EBUSY);
        Ble_Notify_Status();
        error_blink(mode_led(mode));
        Remote_Flush();
        Switches_Clear_All();
        return -EBUSY;
    }

    status_blink_start(mode_led(mode));
    Remote_Set_Mode((uint8_t)mode, true);
    Ble_Notify_Status();

    switch (mode) {
    case APP_MODE_RECORD:
        ret = run_record_mode(&stop_context);
        break;
    case APP_MODE_LOOPBACK:
        ret = run_loopback_mode(&stop_context);
        break;
    case APP_MODE_PLAYBACK:
        ret = phone_stream ? run_phone_stream_mode(&stop_context)
                           : run_playback_mode(&stop_context);
        break;
    default:
        ret = -EINVAL;
        break;
    }

    status_blink_stop();
    Remote_Set_Last_Result(ret);
    Remote_Set_Mode((uint8_t)mode, false);
    Ble_Notify_Status();

    if (ret < 0) {
        /* Missing card or file: signal it, then let the user retry. */
        error_blink(mode_led(mode));
    } else {
        ret = flash_selected_mode(mode, MODE_FLASH_COUNT);
    }

    /* Drop anything the app sent while the mode was running (start, select). */
    Remote_Flush();
    Switches_Clear_All();
    return ret;
}

/* Mode select / start from the app, applied between runs like the buttons. */
static void handle_remote_commands(app_mode_t *mode)
{
    remote_cmd_t cmd;

    while (Remote_Get(&cmd)) {
        switch (cmd.action) {
        case REMOTE_SELECT_MODE:
            *mode = (app_mode_t)cmd.mode;
            Remote_Set_Mode((uint8_t)*mode, false);
            Ble_Notify_Status();
            break;
        case REMOTE_START_MODE:
            (void)run_mode(*mode, false);
            return;
        case REMOTE_START_PHONE_STREAM:
            *mode = APP_MODE_PLAYBACK;
            (void)run_mode(*mode, true);
            return;
        default:
            break;
        }
    }
}

int main(void)
{
    int ret;
    app_mode_t mode;

    ret = configure_vdd_output_3v0();
    if (ret < 0) {
        return ret;
    }

    (void)k_thread_create(&status_blink_thread,
                          status_blink_stack,
                          K_THREAD_STACK_SIZEOF(status_blink_stack),
                          status_blink_thread_entry,
                          NULL,
                          NULL,
                          NULL,
                          K_LOWEST_APPLICATION_THREAD_PRIO,
                          0,
                          K_NO_WAIT);

    ret = Led_Set_All(start);
    if (ret < 0) {
        return ret;
    }

    k_sleep(K_MSEC(STARTUP_LED_ON_MS));

    ret = Led_Set_All(stop);
    if (ret < 0) {
        return ret;
    }

    ret = Switches_Init();
    if (ret < 0) {
        Led_Blink_Forever(1U, ERROR_BLINK_ON_MS, ERROR_BLINK_OFF_MS);
    }

    ret = App_Config_Load(&config);
    if (ret < 0) {
        /* config.json exists but is invalid: fix it on the PC and power cycle. */
        Led_Blink_Forever(CONFIG_ERROR_LED, ERROR_BLINK_ON_MS, ERROR_BLINK_OFF_MS);
    }

    ret = PDM_Init(config.sampling_rate, config.microphones);
    if (ret < 0) {
        Led_Blink_Forever(1U, ERROR_BLINK_ON_MS, ERROR_BLINK_OFF_MS);
    }

    {
        const struct imu_stream_config imu_config = {
            .rate_hz = (uint16_t)config.imu_rate,
            .accel_range_g = (uint16_t)config.imu_accel_range,
            .gyro_range_dps = (uint16_t)config.imu_gyro_range,
            .gravity_rate_hz = (uint16_t)MIN(config.imu_rate, IMU_DEFAULT_GRAVITY_RATE_HZ),
            .flags = IMU_DEFAULT_STREAM_FLAGS,
        };

        /* The IMU loads its firmware in the background (~2 s); recording does not wait for it. */
        (void)Imu_Init(config.imu, &imu_config);
        Imu_Log_Set_Wanted(config.imu && Imu_Is_Present());
    }

    mode = config.mode;
    Remote_Set_Mode((uint8_t)mode, false);
    Remote_Set_Playback_File(config.audio_file_name);

    /* Bluetooth is optional: the PCB keeps working from the buttons without it.
     * A new firmware on its test boot is only kept if Bluetooth works (no
     * Bluetooth = no way to update again); the microphones are already up. */
    if (Ble_Init() < 0) {
        ota_reject();
        error_blink(BLE_LED);
    } else {
        (void)ota_init();
        ota_mark_healthy();
    }

    Switches_Clear_All();

    if (config.auto_start) {
        (void)run_mode(mode, false);
    }

    while (1) {
        ret = show_selected_mode(mode);
        if (ret < 0) {
            Led_Blink_Forever(mode_led(mode), ERROR_BLINK_ON_MS, ERROR_BLINK_OFF_MS);
        }

        handle_remote_commands(&mode);

        if (Switch_Pressed(2U)) {
            wait_for_switch_release(2U);
            (void)run_mode(mode, false);
            continue;
        }

        if (Switch_Pressed(1U)) {
            uint8_t action = read_sw1_action();

            mode = (action == SW1_LONG_PRESS) ? previous_mode(mode) : next_mode(mode);
            Remote_Set_Mode((uint8_t)mode, false);
            Ble_Notify_Status();
            Switches_Clear_All();
        }

        k_sleep(K_MSEC(SWITCH_POLL_MS));
    }
}
