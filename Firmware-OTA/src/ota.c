/*
 * Over-the-air update support (MCUboot + SMP over BLE).
 *
 * The SMP service itself comes from CONFIG_MCUMGR_TRANSPORT_BT. This file:
 *   - reads the running image's version for the Device Information service
 *   - confirms a newly installed image only after it has proven itself
 *     (ota_mark_healthy), so a bad update rolls back on the next reset
 *   - tracks when an upload is running (ota_busy) so audio can pause
 *
 * Update flow driven by the app (mcumgr "test only" mode):
 *   1. upload the signed image into slot 1 while this firmware keeps running
 *   2. mark it as "test" and reset
 *   3. MCUboot swaps the images and boots the new one, unconfirmed
 *   4. the new firmware calls ota_mark_healthy() once BLE and audio work
 *   If step 4 doesn't happen within OTA_HEALTH_TIMEOUT_S (or ota_reject()
 *   is called), the firmware resets itself and MCUboot swaps the old image
 *   back. A crash or power cycle before step 4 does the same.
 *
 * Needs in prj.conf (see OTA_SETUP.md):
 *   CONFIG_MCUMGR_MGMT_NOTIFICATION_HOOKS=y
 *   CONFIG_MCUMGR_GRP_IMG_STATUS_HOOKS=y
 */

#include <stdio.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/reboot.h>
#include <zephyr/storage/flash_map.h>
#include <zephyr/dfu/mcuboot.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/mgmt/mcumgr/mgmt/callbacks.h>
#include <zephyr/logging/log.h>
#include <zephyr/logging/log_ctrl.h>
#include "ota.h"
/* ID of the flash area holding the running image (slot 0). */
#if defined(CONFIG_PARTITION_MANAGER_ENABLED)
#include <pm_config.h>
#define RUNNING_SLOT_ID PM_MCUBOOT_PRIMARY_ID
#else
#define RUNNING_SLOT_ID FIXED_PARTITION_ID(slot0_partition)
#endif

LOG_MODULE_REGISTER(ota, LOG_LEVEL_INF);

/* If an upload stops without a "stopped" event (the phone app was killed,
 * say), audio comes back on its own after this long. A disconnect also
 * clears the busy state straight away. */
#define OTA_BUSY_TIMEOUT_MS  (3 * 60 * 1000)

/* A new image on its test boot has this long to call ota_mark_healthy()
 * before it resets itself to roll back. */
#define OTA_HEALTH_TIMEOUT_S 30

static atomic_t upload_running;
static int64_t upload_started_ms;

static char version_str[24] = "unknown";

/* ---- Version ------------------------------------------------------------ */

static void read_running_version(void)
{
    struct mcuboot_img_header hdr;

    /* With swap-mode MCUboot the running image is always in slot 0. */
    int err = boot_read_bank_header(RUNNING_SLOT_ID, &hdr, sizeof(hdr));
    
    if (err) {
        LOG_WRN("Could not read image header: %d", err);
        return;
    }

    const struct mcuboot_img_sem_ver *v = &hdr.h.v1.sem_ver;

    snprintf(version_str, sizeof(version_str), "%u.%u.%u+%u",
             v->major, v->minor, v->revision, (unsigned int)v->build_num);
}

const char *ota_version_string(void)
{
    return version_str;
}

/* ---- Upload state ------------------------------------------------------- */

bool ota_busy(void)
{
    if (!atomic_get(&upload_running)) {
        return false;
    }
    if (k_uptime_get() - upload_started_ms > OTA_BUSY_TIMEOUT_MS) {
        atomic_clear(&upload_running);
        LOG_WRN("Upload went quiet, resuming audio");
        return false;
    }
    return true;
}

static enum mgmt_cb_return dfu_event(uint32_t event,
                                     enum mgmt_cb_return prev_status,
                                     int32_t *rc, uint16_t *group,
                                     bool *abort_more, void *data,
                                     size_t data_size)
{
    ARG_UNUSED(prev_status);
    ARG_UNUSED(rc);
    ARG_UNUSED(group);
    ARG_UNUSED(abort_more);
    ARG_UNUSED(data);
    ARG_UNUSED(data_size);

    switch (event) {
    case MGMT_EVT_OP_IMG_MGMT_DFU_STARTED:
        upload_started_ms = k_uptime_get();
        atomic_set(&upload_running, 1);
        LOG_INF("Firmware upload started, pausing audio");
        break;

    case MGMT_EVT_OP_IMG_MGMT_DFU_PENDING:
        /* Upload complete and verified; the app will now mark it as
         * "test" and reset us. Stay paused until then. */
        LOG_INF("Firmware upload complete, waiting for reset");
        break;

    case MGMT_EVT_OP_IMG_MGMT_DFU_STOPPED:
        atomic_clear(&upload_running);
        LOG_WRN("Firmware upload stopped, resuming audio");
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

static void ota_disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(reason);

    if (atomic_clear(&upload_running)) {
        LOG_WRN("Disconnected during firmware upload");
    }
}

BT_CONN_CB_DEFINE(ota_conn_callbacks) = {
    .disconnected = ota_disconnected,
};

/* ---- Confirmation ------------------------------------------------------- */

static struct k_work_delayable health_deadline;

void ota_reject(void)
{
    if (boot_is_img_confirmed()) {
        return;     /* a confirmed image has nothing to roll back to */
    }
    LOG_ERR("New firmware %s failed its check -- rebooting to roll back",
            version_str);
    LOG_PANIC();    /* flush the log before resetting */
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
    if (boot_is_img_confirmed()) {
        return;
    }
    k_work_cancel_delayable(&health_deadline);

    int err = boot_write_img_confirmed();

    if (err) {
        LOG_ERR("boot_write_img_confirmed failed: %d", err);
    } else {
        LOG_INF("New firmware %s works -- image confirmed", version_str);
    }
}

int ota_init(void)
{
    read_running_version();
    mgmt_callback_register(&dfu_callback);

    k_work_init_delayable(&health_deadline, health_deadline_fn);

    if (boot_is_img_confirmed()) {
        LOG_INF("Firmware %s (confirmed), OTA ready", version_str);
    } else {
        LOG_WRN("Firmware %s is on TEST boot -- confirming once audio runs "
                "(rollback in %d s otherwise)", version_str, OTA_HEALTH_TIMEOUT_S);
        k_work_schedule(&health_deadline, K_SECONDS(OTA_HEALTH_TIMEOUT_S));
    }
    return 0;
}
