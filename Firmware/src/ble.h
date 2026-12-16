#ifndef BLE_H
#define BLE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>

/*
 * OpenGUT GATT service (128-bit UUIDs 4f47000x-7e2b-4c5e-9b3a-2d6f70656e47),
 * documented in Firmware/README.md:
 *   0002 Audio    notify  live 4 kHz stereo stream
 *   0003 Control  write   [opcode][request id][arguments]
 *   0004 Status   read/notify  device state (protocol version 2)
 *   0005 Response notify  [opcode][request id][result][payload]
 *   0006 Audio In write without response: phone -> DAC stream (phone_stream.h)
 */

int Ble_Init(void);
bool Ble_Is_Connected(void);

/* Back to fast advertising for CONFIG_OPENGUT_ADV_FAST_SECONDS (no-op while a
 * phone is connected). Called on every button press; safe from an interrupt. */
void Ble_Adv_Wake(void);

/* Push the Status characteristic now (after a mode or file change). */
void Ble_Notify_Status(void);

/* Phone stream flow control: give the phone more credits, report underruns. */
void Ble_Send_Phone_Credits(uint16_t credits, uint16_t underruns);

/* Long transfers (ble_file.c): one complete Response message, up to
 * Ble_Response_Max() bytes. `done` runs once the stack has sent it.
 * -EACCES if the phone has not enabled Response notifications. */
#define BLE_RESPONSE_MAX_DATA 237U /* 247-byte MTU - 3 ATT - 3 header - 4 offset */
int Ble_Response_Notify(struct bt_conn *conn, const uint8_t *message, size_t length,
                        bt_gatt_complete_func_t done, void *user_data);
size_t Ble_Response_Max(struct bt_conn *conn);

#endif /* BLE_H */
