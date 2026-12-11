#ifndef OTA_H
#define OTA_H

#include <stdbool.h>
#include <zephyr/mgmt/mcumgr/transport/smp_bt.h>

/* SMP service UUID, advertised so the app / nRF Device Manager can find it. */
#define OTA_SMP_UUID_VAL  SMP_BT_SVC_UUID_VAL

/*
 * Call after ble_app_init().
 *
 * Reads the running image's version from its MCUboot header and registers
 * for firmware-upload events. It does NOT confirm the image any more:
 * a freshly updated image runs in "test" mode and is only confirmed by
 * ota_mark_healthy() once the firmware has proven it works. If that doesn't
 * happen within 30 s, or it crashes or is reset first, MCUboot rolls back
 * to the previous image.
 *
 * Returns 0 or -errno (a failure here never stops BLE or audio).
 */
int ota_init(void);

/*
 * Call once the firmware is known to work (BLE up and audio running).
 * Confirms the running image if it is still in test mode; does nothing
 * if it is already confirmed. Safe to call repeatedly.
 */
void ota_mark_healthy(void);

/*
 * Call when the firmware knows it is broken (e.g. audio failed to start).
 * On a test boot this resets the board so MCUboot rolls back to the
 * previous image; on a confirmed image it does nothing. A test boot that
 * calls neither function rolls back by itself after 30 s.
 */
void ota_reject(void);

/* True while a firmware upload is running. Audio streaming pauses during
 * this time so the upload gets the whole BLE link. */
bool ota_busy(void);

/* Running firmware version, e.g. "1.3.0+0" (from the MCUboot header, i.e.
 * the version the image was signed with). "unknown" if it can't be read. */
const char *ota_version_string(void);

#endif /* OTA_H */
