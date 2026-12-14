#ifndef BLE_FILE_H
#define BLE_FILE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <zephyr/bluetooth/conn.h>

/*
 * Download files from the SD card over Bluetooth (Control opcodes 0x22-0x24,
 * Firmware/README.md "Bluetooth protocol"). Based on Lithira Budvin's
 * file_service.c (Firmware-OTA).
 *
 * The transfer runs on its own low-priority thread so the command queue stays
 * free (cancel, stop). Files are refused while a mode runs, and a transfer
 * stops when a mode starts: the recorder always has the card first.
 */

/* Starts sending `name` (root or REC/) from byte `offset`. Replies come on the
 * Response characteristic; returns a negative errno if it cannot start. */
int Ble_File_Read(struct bt_conn *conn, uint8_t request_id, uint32_t offset,
                  const uint8_t *name, size_t name_length);

/* Runs the bowel-sound classifier on a WAV file (16 kHz, 16-bit, mono or
 * stereo [ambient, body]); events and progress come on Response. */
int Ble_File_Analyze(struct bt_conn *conn, uint8_t request_id, const uint8_t *name,
                     size_t name_length);

/* Stops a running transfer; it ends with result -EINTR. */
void Ble_File_Cancel(void);

/* Size of `name` (root or REC/), for a progress bar before reading. */
int Ble_File_Size(const uint8_t *name, size_t name_length, uint32_t *size);

bool Ble_File_Busy(void);

#endif /* BLE_FILE_H */
