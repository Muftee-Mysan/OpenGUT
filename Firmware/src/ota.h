#ifndef OTA_H
#define OTA_H

/*
 * Firmware updates over Bluetooth (MCUboot + mcumgr SMP). See ota.c.
 * Based on Lithira Budvin's Firmware-OTA (ota-app-control branch).
 */

#include <stdbool.h>

/* Read the running version, register the upload hooks, and arm the
 * rollback deadline when this image is on its test boot. Call once,
 * after Bluetooth is up. */
int ota_init(void);

/* The firmware works (Bluetooth up, microphones initialised): keep this
 * image. No-op on an already confirmed image. */
void ota_mark_healthy(void);

/* A new image failed its start-up check: reset so MCUboot swaps the
 * previous image back. No-op on a confirmed image. */
void ota_reject(void);

/* True while a firmware upload is running; modes must not start then. */
bool ota_busy(void);

/* Running image version as MCUboot booted it, e.g. "1.2.0+0". */
const char *ota_version_string(void);

#endif /* OTA_H */
