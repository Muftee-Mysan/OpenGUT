/*
 * Firmware updates over Bluetooth: MCUboot + mcumgr SMP.
 * Based on Lithira Budvin's Firmware-OTA (ota-app-control branch).
 *
 * The SMP service itself comes from CONFIG_MCUMGR_TRANSPORT_BT. This file:
 *   - reads the running image's version (Device Information, device_info.c)
 *   - refuses an upload while a mode runs: writing the flash stalls the CPU
 *     and would drop audio blocks from a recording or playback
 *   - refuses an SMP reset while a mode runs
 *   - tracks a running upload (ota_busy) so modes do not start meanwhile,
 *     and shows it in the Status characteristic (BLE_STATUS_UPDATING)
 *   - confirms a newly installed image only after it has proven itself
 *     (ota_mark_healthy), so a bad update rolls back on the next reset
 *
 * Update flow driven by the app (mcumgr "test" mode):
 *   1. upload the signed image into slot 1 while this firmware keeps running
 *   2. mark it as "test" and reset
 *   3. MCUboot swaps the images and boots the new one, unconfirmed
 *   4. the new firmware calls ota_mark_healthy() once Bluetooth and the
 *      microphones are up
 * If step 4 does not happen within OTA_HEALTH_TIMEOUT_S (or ota_reject() is
 * called), the firmware resets itself and MCUboot swaps the old image back.
 * A crash or power cycle before step 4 does the same.
 *
 * Only images signed with the key the bootloader was built with are accepted
 * (Firmware/README.md, "Firmware updates over Bluetooth").
 */

#include "ota.h"

#include <stdio.h>

#include <zephyr/bluetooth/conn.h>
#include <zephyr/dfu/mcuboot.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/logging/log_ctrl.h>
#include <zephyr/mgmt/mcumgr/mgmt/callbacks.h>
#include <zephyr/mgmt/mcumgr/mgmt/mgmt_defines.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/reboot.h>

#include "ble.h"
#include "remote.h"

#if defined(CONFIG_PARTITION_MANAGER_ENABLED)
#include <pm_config.h>
#define RUNNING_SLOT_ID PM_MCUBOOT_PRIMARY_ID
#else
#define RUNNING_SLOT_ID FIXED_PARTITION_ID(slot0_partition)
#endif

LOG_MODULE_REGISTER(ota, LOG_LEVEL_INF);

/* If an upload stops without a "stopped" event (the phone app was killed,
 * say), modes are allowed again after this long. A disconnect also clears
 * the busy state straight away. */
#define OTA_BUSY_TIMEOUT_MS (3 * 60 * 1000)

/* A new image on its test boot has this long to call ota_mark_healthy()
 * before it resets itself to roll back. */
#define OTA_HEALTH_TIMEOUT_S 30

static atomic_t upload_running;
static int64_t upload_started_ms;
static char version_str[24] = "unknown";
static struct k_work_delayable health_deadline;

/* ---- Version ------------------------------------------------------------ */

static void read_running_version(void)
{
    struct mcuboot_img_header hdr;
    int err;

    /* With swap-mode MCUboot the running image is always in slot 0. */
    err = boot_read_bank_header(RUNNING_SLOT_ID, &hdr, sizeof(hdr));
    if (err) {
        LOG_WRN("Could not read image header: %d", err);
        return;
    }

    (void)snprintf(version_str, sizeof(version_str), "%u.%u.%u+%u",
                   hdr.h.v1.sem_ver.major, hdr.h.v1.sem_ver.minor,
                   hdr.h.v1.sem_ver.revision, (unsigned int)hdr.h.v1.sem_ver.build_num);
}

const char *ota_version_string(void)
{
    return version_str;
}

/* ---- Upload state ------------------------------------------------------- */

static void set_upload_running(bool running)
{
    bool was = atomic_set(&upload_running, running ? 1 : 0) != 0;

    if (running) {
        upload_started_ms = k_uptime_get();
    }
    if (was != running) {
        Ble_Notify_Status();
    }
}

bool ota_busy(void)
{
    if (!atomic_get(&upload_running)) {
        return false;
    }
    if (k_uptime_get() - upload_started_ms > OTA_BUSY_TIMEOUT_MS) {
        LOG_WRN("Upload went quiet, modes allowed again");
        set_upload_running(false);
        return false;
    }
    return true;
}

static enum mgmt_cb_return dfu_event(uint32_t event, enum mgmt_cb_return prev_status,
                                     int32_t *rc, uint16_t *group, bool *abort_more,
                                     void *data, size_t data_size)
{
    ARG_UNUSED(prev_status);
    ARG_UNUSED(group);
    ARG_UNUSED(abort_more);
    ARG_UNUSED(data);
    ARG_UNUSED(data_size);

    switch (event) {
    case MGMT_EVT_OP_IMG_MGMT_DFU_CHUNK:
        /* Every upload packet: refuse while a mode runs. */
        if (Remote_Is_Running()) {
            *rc = MGMT_ERR_EBUSY; /* SMP error code, hence MGMT_CB_ERROR_RC */
            return MGMT_CB_ERROR_RC;
        }
        break;

    case MGMT_EVT_OP_IMG_MGMT_DFU_STARTED:
        set_upload_running(true);
        LOG_INF("Firmware upload started");
        break;

    case MGMT_EVT_OP_IMG_MGMT_DFU_PENDING:
        /* Upload complete and verified; the app now marks it as "test" and
         * resets the board. Stay busy until then. */
        LOG_INF("Firmware upload complete, waiting for reset");
        break;

    case MGMT_EVT_OP_IMG_MGMT_DFU_STOPPED:
        set_upload_running(false);
        LOG_WRN("Firmware upload stopped");
        break;

    default:
        break;
    }

    return MGMT_CB_OK;
}

static struct mgmt_callback dfu_callback = {
    .callback = dfu_event,
    .event_id = MGMT_EVT_OP_IMG_MGMT_ALL,
};

/* The SMP service needs no pairing (like the OpenGUT service), so anyone in
 * range could send a reset: refuse it while a mode runs, or a recording would
 * be cut off without its WAV header written. */
static enum mgmt_cb_return reset_event(uint32_t event, enum mgmt_cb_return prev_status,
                                       int32_t *rc, uint16_t *group, bool *abort_more,
                                       void *data, size_t data_size)
{
    ARG_UNUSED(event);
    ARG_UNUSED(prev_status);
    ARG_UNUSED(group);
    ARG_UNUSED(abort_more);
    ARG_UNUSED(data);
    ARG_UNUSED(data_size);

    if (Remote_Is_Running()) {
        LOG_WRN("Reset request refused: a mode is running");
        *rc = MGMT_ERR_EBUSY;
        return MGMT_CB_ERROR_RC;
    }
    return MGMT_CB_OK;
}

static struct mgmt_callback reset_callback = {
    .callback = reset_event,
    .event_id = MGMT_EVT_OP_OS_MGMT_RESET,
};

static void ota_disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(reason);

    if (atomic_get(&upload_running)) {
        LOG_WRN("Disconnected during firmware upload");
        set_upload_running(false);
    }
}

BT_CONN_CB_DEFINE(ota_conn_callbacks) = {
    .disconnected = ota_disconnected,
};

/* ---- Confirmation ------------------------------------------------------- */

void ota_reject(void)
{
    if (boot_is_img_confirmed()) {
        return; /* a confirmed image has nothing to roll back to */
    }
    LOG_ERR("New firmware %s failed its check, rebooting to roll back", version_str);
    LOG_PANIC();
    sys_reboot(SYS_REBOOT_COLD);
}

static void health_deadline_fn(struct k_work *work)
{
    ARG_UNUSED(work);
    LOG_ERR("Not confirmed within %d s", OTA_HEALTH_TIMEOUT_S);
    ota_reject();
}

void ota_mark_healthy(void)
{
    int err;

    if (boot_is_img_confirmed()) {
        return;
    }
    (void)k_work_cancel_delayable(&health_deadline);

    err = boot_write_img_confirmed();
    if (err) {
        LOG_ERR("boot_write_img_confirmed failed: %d", err);
    } else {
        LOG_INF("New firmware %s works, image confirmed", version_str);
    }
}

int ota_init(void)
{
    read_running_version();
    mgmt_callback_register(&dfu_callback);
    mgmt_callback_register(&reset_callback);
    k_work_init_delayable(&health_deadline, health_deadline_fn);

    if (boot_is_img_confirmed()) {
        LOG_INF("Firmware %s (confirmed), updates ready", version_str);
    } else {
        LOG_WRN("Firmware %s on its TEST boot: confirming once it is up (rollback in %d s otherwise)",
                version_str, OTA_HEALTH_TIMEOUT_S);
        (void)k_work_schedule(&health_deadline, K_SECONDS(OTA_HEALTH_TIMEOUT_S));
    }
    return 0;
}
